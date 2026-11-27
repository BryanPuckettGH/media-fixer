"""Tests for plexfixer.organize (plan_layout and its helpers).

Units are built by hand with a small factory that classifies files through
names.classify_file / art_type / subtitle_info, so they look like real scan
output. scan.py, identify.py and decide.py are NOT imported.

Every plan made in these tests goes through check_plan(), which checks the
invariants the rest of the program relies on (real sources, unique
destinations, nothing in skipped folders, deterministic output, plain-English
reasons, executable order).
"""
from __future__ import annotations

import collections
import os
import random
import re
import time
import unittest
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from plexfixer import names, organize
from plexfixer.fsview import join_rel
from plexfixer.models import (
    WANTED_ART,
    DuplicateGroup,
    FileEntry,
    Identity,
    Kind,
    Member,
    MovieUnit,
    Operation,
    ProbeInfo,
    QualityFlag,
    ScanResult,
    Settings,
    SkippedDir,
    to_jsonable,
)
from plexfixer.organize import guess_subtitle_language, movie_folder_name, plan_layout

HERE = os.path.dirname(os.path.abspath(__file__))
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")

GB = 1_000_000_000
MB = 1_000_000

TMM_ART = ("poster.jpg", "fanart.jpg", "clearlogo.png", "clearart.png", "banner.jpg",
           "discart.png", "keyart.jpg", "landscape.jpg")


# ---------------------------------------------------------------------------
# Factories
# ---------------------------------------------------------------------------

def make_entry(relpath: str, size: int, folder: str) -> FileEntry:
    """A FileEntry classified the way the scanner would classify it."""
    name = relpath.rsplit("/", 1)[-1]
    rel = relpath[len(folder) + 1:] if folder else relpath
    subdir = rel.rsplit("/", 1)[0] if "/" in rel else None
    kind, extra = names.classify_file(name, size, in_extras_dir=subdir)
    entry = FileEntry(relpath=relpath, name=name, size=size, mtime=0.0, kind=kind,
                      extra_type=extra)
    if kind == Kind.ARTWORK:
        entry.art_type = names.art_type(name)
    if kind == Kind.SUBTITLE:
        entry.sub_lang, entry.sub_flags = names.subtitle_info(name)
    return entry


_LIST_FOR_KIND = {
    Kind.VIDEO: "videos", Kind.SAMPLE: "samples", Kind.EXTRA: "extras",
    Kind.SUBTITLE: "subtitles", Kind.ARTWORK: "artwork", Kind.NFO: "nfos",
    Kind.JUNK: "junk", Kind.SYSTEM: "system",
}


def make_unit(folder: str, files: Sequence, container: Optional[str] = None,
              shared: bool = False, disc: bool = False, tier: Optional[int] = None,
              video_size: int = 8 * GB) -> MovieUnit:
    """Build a MovieUnit. `files` are names (or "Sub/name") below the folder,
    or (name, size) pairs; videos default to video_size, other files to 100 kB."""
    lists: Dict[str, List[FileEntry]] = collections.defaultdict(list)
    for item in files:
        name, size = (item, None) if isinstance(item, str) else item
        relpath = join_rel(folder, name)
        if size is None:
            ext = os.path.splitext(name)[1].lower()
            size = video_size if ext in (".mkv", ".mp4", ".avi", ".m4v") and "sample" not in \
                name.lower() else 100_000
        entry = make_entry(relpath, size, folder)
        if entry.kind == Kind.VIDEO and "/" in name and not disc:
            lists["other"].append(entry)   # like the scan: only top-level videos are the movie
            continue
        if disc and entry.kind in (Kind.OTHER, Kind.VIDEO):
            lists["videos" if entry.name.lower().endswith((".vob", ".iso")) else "other"].append(entry)
            continue
        lists[_LIST_FOR_KIND.get(entry.kind, "other")].append(entry)
    videos = lists.pop("videos")
    unit = MovieUnit(id=videos[0].relpath, folder_relpath=folder, container_relpath=container,
                     videos=videos, shared_folder=shared, disc_structure=disc, **lists)
    if folder and not shared:
        unit.parsed_folder = names.parse_name(folder.rsplit("/", 1)[-1])
    unit.parsed_file = names.parse_name(videos[0].name, is_file=True)
    if tier is not None:
        unit.probe = ProbeInfo(ok=True, width=int(tier * 16 / 9), height=tier, tier=tier,
                               tier_label="4K" if tier == 2160 else "{}p".format(tier),
                               duration_s=6000.0)
    return unit


def ident(unit: MovieUnit, title: str, year: Optional[int], key: Optional[str] = None,
          collection: Optional[str] = None, edition: Optional[str] = None,
          confidence: str = "high", notes: Optional[List[str]] = None) -> Identity:
    key = key or "imdb:tt{:07d}".format(abs(hash((title, year))) % 10_000_000)
    return Identity(key=key, title=title, year=year, edition=edition, collection=collection,
                    source="nfo", confidence=confidence, notes=list(notes or []))


def make_scan(units: Iterable[MovieUnit], skipped: Sequence[SkippedDir] = (),
              partials: Sequence[FileEntry] = (), loose: Sequence[FileEntry] = (),
              empty: Sequence[str] = ()) -> ScanResult:
    return ScanResult(root="/test/Movies", units=list(units), skipped_dirs=list(skipped),
                      partial_downloads=list(partials), loose_files=list(loose),
                      empty_dirs=list(empty))


def loose(relpath: str, size: int = 6148) -> FileEntry:
    return make_entry(relpath, size, relpath.rsplit("/", 1)[0] if "/" in relpath else "")


def tmm_folder(folder: str, stem: str, ext: str = ".mp4", extra: Sequence = (),
               movieset: bool = True) -> List:
    """Files of a tinyMediaManager-style movie folder."""
    files = [stem + ext, stem + ".nfo"] + ["{}-{}".format(stem, a) for a in TMM_ART]
    if movieset:
        files += ["movieset-poster.jpg", "movieset-fanart.jpg"]
    return files + list(extra)


# ---------------------------------------------------------------------------
# Invariants
# ---------------------------------------------------------------------------

_OP_ORDER = {"to_holding": 0, "mkdir": 1, "move": 2, "rmdir_if_empty": 3}
_CATEGORIES = {"duplicate", "quality", "junk", "sample", "organize", "artwork", "cleanup", "leftover"}


def _ancestors(path: str) -> List[str]:
    out = []
    while "/" in path:
        path = path.rsplit("/", 1)[0]
        out.append(path)
    return out


def _under(path: str, folder: str) -> bool:
    p, f = path.casefold(), folder.casefold()
    return p == f or p.startswith(f + "/")


def _all_files(scan: ScanResult) -> Dict[str, FileEntry]:
    out = {}
    for unit in scan.units:
        for group in (unit.videos, unit.samples, unit.extras, unit.subtitles, unit.artwork,
                      unit.nfos, unit.junk, unit.system, unit.other):
            for entry in group:
                out[entry.relpath] = entry
    for entry in list(scan.partial_downloads) + list(scan.loose_files):
        out[entry.relpath] = entry
    return out


def _all_dirs(scan: ScanResult) -> set:
    dirs = set()
    for relpath in _all_files(scan):
        dirs.update(_ancestors(relpath))
    for unit in scan.units:
        if unit.folder_relpath:
            dirs.add(unit.folder_relpath)
            dirs.update(_ancestors(unit.folder_relpath))
    for d in scan.empty_dirs:
        dirs.add(d.strip("/"))
        dirs.update(_ancestors(d.strip("/")))
    for s in scan.skipped_dirs:
        dirs.update(_ancestors(s.relpath))
    return dirs


def run_plan(tc: unittest.TestCase, scan: ScanResult, identities: Dict[str, Identity],
             groups: Sequence[DuplicateGroup] = (), flags: Sequence[QualityFlag] = (),
             settings: Optional[Settings] = None):
    """plan_layout + every invariant check. Returns (layout, ops, collections)."""
    settings = settings or Settings()
    result = plan_layout(scan, identities, list(groups), list(flags), settings)
    check_plan(tc, scan, identities, groups, flags, settings, result)
    return result


def check_plan(tc, scan, identities, groups, flags, settings, result) -> None:
    layout, ops, colls = result
    files = _all_files(scan)
    dirs = _all_dirs(scan)
    skipped = [s.relpath for s in scan.skipped_dirs]
    # 1. sources are real scan paths; nothing inside a skipped folder
    for op in ops:
        tc.assertIn(op.op, _OP_ORDER, op)
        if op.op in ("move", "to_holding", "rmdir_if_empty"):
            tc.assertTrue(op.src in files or op.src in dirs, "unknown src: {}".format(op))
        if op.op == "rmdir_if_empty":
            tc.assertIn(op.src, dirs, op)
        for path in (op.src, op.dst):
            if path:
                tc.assertFalse(any(_under(path, s) for s in skipped), "in skipped dir: {}".format(op))
        # 2. plain-English reason, known status/category
        tc.assertTrue(op.reason and re.search(r"[A-Za-z]{3}", op.reason), op)
        tc.assertTrue(op.reason[0].isupper() and op.reason.endswith("."), op.reason)
        tc.assertNotIn("None", op.reason)
        tc.assertIn(op.status, ("auto", "review"), op)
        tc.assertIn(op.category, _CATEGORIES, op)
    # 3. unique destinations (library and holding separately, case-insensitive) and sources
    lib_dsts = [op.dst.casefold() for op in ops if op.op in ("move", "mkdir")]
    tc.assertEqual(len(lib_dsts), len(set(lib_dsts)), "duplicate library dst")
    hold_dsts = [op.dst for op in ops if op.op == "to_holding"]
    tc.assertEqual(len(hold_dsts), len(set(hold_dsts)), "duplicate holding dst")
    srcs = [op.src for op in ops if op.src]
    tc.assertEqual(len(srcs), len(set(srcs)), "two ops with the same src")
    # 4. order: holding, mkdir, move, rmdir
    kinds = [_OP_ORDER[op.op] for op in ops]
    tc.assertEqual(kinds, sorted(kinds), "operations out of order")
    # 5. no holding op nested inside another holding folder
    held = [op.src for op in ops if op.op == "to_holding"]
    held_set = set(held)
    for src in held:
        tc.assertFalse(any(a in held_set for a in _ancestors(src)), "nested hold: " + src)

    def gone(path: str) -> bool:
        return path in held_set or any(a in held_set for a in _ancestors(path))
    # 6. mkdir parents exist (or were made earlier); move parents exist after mkdirs
    existing = {d.casefold() for d in dirs if not gone(d)}
    made = set()
    for op in ops:
        if op.op == "mkdir":
            tc.assertNotIn(op.dst.casefold(), existing, "mkdir of an existing folder: " + op.dst)
            parent = op.dst.rsplit("/", 1)[0] if "/" in op.dst else ""
            tc.assertTrue(parent == "" or parent.casefold() in existing | made,
                          "mkdir before its parent: " + op.dst)
            made.add(op.dst.casefold())
        if op.op == "move":
            parent = op.dst.rsplit("/", 1)[0] if "/" in op.dst else ""
            tc.assertTrue(parent == "" or parent.casefold() in existing | made,
                          "move into a missing folder: {}".format(op))
    # 7. a move never lands on a file that is still there (other than itself)
    remaining = {p.casefold(): p for p in files if not gone(p)}
    for op in ops:
        if op.op == "move":
            holder = remaining.get(op.dst.casefold())
            tc.assertTrue(holder is None or holder.casefold() == op.src.casefold(),
                          "move onto another file: {}".format(op))
    # 8. rmdir: deepest first, never a folder that receives files
    rmdirs = [op.src for op in ops if op.op == "rmdir_if_empty"]
    for i, src in enumerate(rmdirs):
        tc.assertFalse(any(_under(later, src) and later != src for later in rmdirs[i + 1:]),
                       "rmdir parent before child: " + src)
    used = set()
    for op in ops:
        if op.op in ("move", "mkdir"):
            used.add(op.dst.casefold())
            used.update(a.casefold() for a in _ancestors(op.dst))
    for src in rmdirs:
        tc.assertNotIn(src.casefold(), used, "rmdir of a folder that receives files: " + src)
    # 9. layout: kept units only, valid targets
    # a unit is in the layout exactly when it is not sent away as a duplicate/quality removal
    removed = {op.unit_id for op in ops if op.op == "to_holding"
               and op.category in ("duplicate", "quality")}
    unit_ids = {u.id for u in scan.units}
    tc.assertEqual({i.unit_id for i in layout} | removed, unit_ids)
    for item in layout:
        tc.assertIn(item.unit_id, unit_ids)
        tc.assertNotIn(item.unit_id, removed)
        tc.assertTrue(item.target_video_names)
        tc.assertTrue(all(a in WANTED_ART for a in item.missing_art))
        for note in item.notes:
            tc.assertTrue(note and re.search(r"[A-Za-z]{3}", note), note)
    tc.assertEqual([i.unit_id for i in layout], sorted(i.unit_id for i in layout))
    for name, ids in colls.items():
        tc.assertEqual(ids, sorted(ids))
    # 10. deterministic: same input -> identical output, also with units shuffled
    again = plan_layout(scan, identities, list(groups), list(flags), settings)
    tc.assertEqual(to_jsonable(list(again)), to_jsonable(list(result)))
    shuffled = ScanResult(**{**scan.__dict__, "units": list(reversed(scan.units))})
    rnd = random.Random(7)
    shuffled_groups = list(groups)
    rnd.shuffle(shuffled_groups)
    third = plan_layout(shuffled, identities, shuffled_groups, list(reversed(list(flags))), settings)
    tc.assertEqual(to_jsonable(list(third)), to_jsonable(list(result)))


def ops_for(ops: List[Operation], kind: Optional[str] = None, unit_id: Optional[str] = None):
    return [o for o in ops if (kind is None or o.op == kind)
            and (unit_id is None or o.unit_id == unit_id)]


def move_map(ops: List[Operation]) -> Dict[str, str]:
    return {o.src: o.dst for o in ops if o.op == "move"}


def item_for(layout, unit_id):
    return next(i for i in layout if i.unit_id == unit_id)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class KungFuPandaCollectionTest(unittest.TestCase):
    def setUp(self):
        specs = [("Kung Fu Panda (2008) 720p", "Kung Fu Panda", 2008),
                 ("Kung Fu Panda 2 (2011) 1080p", "Kung Fu Panda 2", 2011),
                 ("Kung Fu Panda 3 (2016) 1080p", "Kung Fu Panda 3", 2016)]
        self.units, self.ids = [], {}
        for i, (folder, title, year) in enumerate(specs):
            unit = make_unit(folder, tmm_folder(folder, folder))
            # make the movieset pictures differ in size so the choice is visible
            for art in unit.artwork:
                if art.name.startswith("movieset-"):
                    art.size = 500_000 + i * 1000
            self.units.append(unit)
            self.ids[unit.id] = ident(unit, title, year, collection="Kung Fu Panda")
        self.scan = make_scan(self.units)
        self.layout, self.ops, self.colls = run_plan(self, self.scan, self.ids)
        self.moves = move_map(self.ops)

    def test_movie_targets(self):
        first = self.units[0]
        target = "Kung Fu Panda/Kung Fu Panda (2008) [720p]"
        self.assertEqual(self.moves[first.videos[0].relpath], target + "/Kung Fu Panda (2008) [720p].mp4")
        self.assertEqual(self.moves[first.nfos[0].relpath], target + "/Kung Fu Panda (2008) [720p].nfo")
        got = {self.moves[a.relpath] for a in first.artwork if not a.name.startswith("movieset-")}
        want = {target + "/" + a for a in TMM_ART}
        self.assertEqual(got, want)
        item = item_for(self.layout, first.id)
        self.assertEqual(item.target_folder, target)
        self.assertEqual(item.target_video_names, ["Kung Fu Panda (2008) [720p].mp4"])
        self.assertEqual(item.collection, "Kung Fu Panda")
        self.assertTrue(item.changed)
        self.assertEqual(item.missing_art, [])
        self.assertEqual(self.colls, {"Kung Fu Panda": sorted(u.id for u in self.units)})

    def test_one_collection_poster_and_fanart(self):
        posters = [d for d in self.moves.values() if d.startswith("Kung Fu Panda/poster")]
        fanarts = [d for d in self.moves.values() if d.startswith("Kung Fu Panda/fanart")]
        self.assertEqual(posters, ["Kung Fu Panda/poster.jpg"])
        self.assertEqual(fanarts, ["Kung Fu Panda/fanart.jpg"])
        winner = [s for s, d in self.moves.items() if d == "Kung Fu Panda/poster.jpg"][0]
        self.assertTrue(winner.startswith("Kung Fu Panda 3 (2016)"))   # the biggest copy
        held = [o for o in self.ops if o.op == "to_holding" and "movieset-" in o.src]
        self.assertEqual(len(held), 4)
        for op in held:
            self.assertEqual((op.category, op.status), ("cleanup", "auto"))
            self.assertIn("collection artwork", op.reason)

    def test_mkdir_order_and_rmdir(self):
        mkdirs = [o.dst for o in self.ops if o.op == "mkdir"]
        self.assertEqual(mkdirs[0], "Kung Fu Panda")
        self.assertEqual(mkdirs[1:], ["Kung Fu Panda/Kung Fu Panda (2008) [720p]",
                                      "Kung Fu Panda/Kung Fu Panda 2 (2011) [1080p]",
                                      "Kung Fu Panda/Kung Fu Panda 3 (2016) [1080p]"])
        self.assertIn("collection", self.ops[[o.dst for o in self.ops].index("Kung Fu Panda")].reason)
        rmdirs = sorted(o.src for o in self.ops if o.op == "rmdir_if_empty")
        self.assertEqual(rmdirs, sorted(u.folder_relpath for u in self.units))


class CollectionSizeTest(unittest.TestCase):
    def test_single_movie_collection_goes_to_root(self):
        a = make_unit("Alien (1979) 1080p", ["Alien (1979) 1080p.mkv", "movieset-poster.jpg"])
        b = make_unit("Pixels 1080p", ["Pixels 1080p.mkv"])
        ids = {a.id: ident(a, "Alien", 1979, collection="Alien"),
               b.id: ident(b, "Pixels", 2015)}
        layout, ops, colls = run_plan(self, make_scan([a, b]), ids)
        self.assertEqual(colls, {})
        self.assertEqual(item_for(layout, a.id).target_folder, "Alien (1979) [1080p]")
        self.assertIsNone(item_for(layout, a.id).collection)
        moves = move_map(ops)
        # movieset art stays with the movie when there is no collection folder
        self.assertEqual(moves["Alien (1979) 1080p/movieset-poster.jpg"],
                         "Alien (1979) [1080p]/movieset-poster.jpg")
        self.assertNotIn("Alien", [o.dst for o in ops if o.op == "mkdir"])

    def test_two_copies_of_one_movie_are_not_a_collection(self):
        a = make_unit("Alien (1979) 2160p", ["Alien (1979) 2160p.mkv"], tier=2160)
        b = make_unit("Alien (1979) 1080p", ["Alien (1979) 1080p.mkv"], tier=1080)
        key = "imdb:tt0078748"
        ids = {a.id: ident(a, "Alien", 1979, key=key, collection="Alien"),
               b.id: ident(b, "Alien", 1979, key=key, collection="Alien")}
        layout, ops, colls = run_plan(self, make_scan([a, b]), ids)
        self.assertEqual(colls, {})
        self.assertEqual({i.target_folder for i in layout}, {"Alien (1979) [4K]"})

    def test_collection_min_movies_setting(self):
        units = [make_unit("Top Gun (1986)", ["Top Gun (1986).mkv"]),
                 make_unit("Top Gun Maverick (2022)", ["Top Gun Maverick (2022).mkv"])]
        ids = {units[0].id: ident(units[0], "Top Gun", 1986, collection="Top Gun"),
               units[1].id: ident(units[1], "Top Gun: Maverick", 2022, collection="Top Gun")}
        _l, ops, colls = run_plan(self, make_scan(units), ids, settings=Settings(collection_min_movies=3))
        self.assertEqual(colls, {})
        _l, ops, colls = run_plan(self, make_scan(units), ids)
        self.assertEqual(list(colls), ["Top Gun"])
        self.assertIn("Top Gun/Top Gun - Maverick (2022)/Top Gun - Maverick (2022).mkv",
                      move_map(ops).values())


class NamingTest(unittest.TestCase):
    def test_top_gun_imax(self):
        u = make_unit("Top Gun - Maverick - IMAX (2022) 2160p",
                      ["Top Gun - Maverick - IMAX (2022) 2160p.mkv"])
        ids = {u.id: ident(u, "Top Gun: Maverick", 2022, edition="IMAX")}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        item = item_for(layout, u.id)
        self.assertEqual(item.target_folder, "Top Gun - Maverick (2022) {edition-IMAX} [4K]")
        self.assertEqual(item.target_video_names, ["Top Gun - Maverick (2022) {edition-IMAX} [4K].mkv"])

    def test_movie_folder_name(self):
        self.assertEqual(movie_folder_name("Alien", 1979, None), "Alien (1979)")
        self.assertEqual(movie_folder_name("Alien", 1979, "Director's Cut"),
                         "Alien (1979) {edition-Director's Cut}")
        self.assertEqual(movie_folder_name("Alien", 1979, "IMAX", 2), "Alien (1979) (2) {edition-IMAX}")
        self.assertEqual(movie_folder_name("Pixels", None, None), "Pixels")
        self.assertEqual(movie_folder_name("", None, None), "Untitled")
        self.assertEqual(movie_folder_name("What?: A <Movie>", 2001, None), "What - A Movie (2001)")
        long = movie_folder_name("Word " * 60, 1999, "Extended Edition")
        self.assertLessEqual(len(long), organize.FOLDER_NAME_MAX_CHARS)
        self.assertTrue(long.endswith(" (1999) {edition-Extended}"))
        long = movie_folder_name("Word " * 60, 1999, "Extended Edition", 3, quality="4K HDR")
        self.assertLessEqual(len(long), organize.FOLDER_NAME_MAX_CHARS)
        self.assertTrue(long.endswith(" (1999) (3) {edition-Extended} [4K HDR]"), long)

    def test_movie_folder_name_with_edition_and_quality(self):
        # order: Title (Year) (N) {edition-X} [quality]; the edition is the short word
        self.assertEqual(movie_folder_name("Alien", 1979, "Extended Edition", quality="4K HDR"),
                         "Alien (1979) {edition-Extended} [4K HDR]")
        self.assertEqual(movie_folder_name("Alien", 1979, "Director's Cut", quality="1080p"),
                         "Alien (1979) {edition-Director's Cut} [1080p]")
        self.assertEqual(movie_folder_name("Alien", 1979, "IMAX", 2, quality="1080p"),
                         "Alien (1979) (2) {edition-IMAX} [1080p]")
        self.assertEqual(movie_folder_name("Alien", 1979, None, quality="SD"), "Alien (1979) [SD]")
        self.assertEqual(movie_folder_name("Alien", 1979, "Remastered", quality="4K"), "Alien (1979) [4K]")
        self.assertEqual(movie_folder_name("Alien", 1979, None, quality=None), "Alien (1979)")

    def test_edition_label(self):
        self.assertEqual(names.edition_label("Extended Edition"), "Extended")
        self.assertIsNone(names.edition_label("Remastered"))
        self.assertIsNone(names.edition_label("Theatrical"))
        self.assertIsNone(names.edition_label("Uncut", "South Park - Bigger, Longer & Uncut"))
        self.assertEqual(names.edition_label("Uncut", "South Park"), "Uncut")
        self.assertIsNone(names.edition_label(None))

    def test_quality_tag(self):
        def tag(tier=None, hdr=None, folder="Pixels", file="Pixels.mkv"):
            unit = make_unit(folder, [file], tier=tier)
            if hdr is not None:
                unit.probe.hdr = hdr
            return organize.quality_tag(unit)
        self.assertEqual(tag(2160, "HDR10"), "4K HDR")
        self.assertEqual(tag(2160, "DV"), "4K HDR")
        self.assertEqual(tag(2160), "4K")
        self.assertEqual(tag(1080, "HDR10"), "1080p HDR")
        self.assertEqual(tag(1080), "1080p")
        self.assertEqual(tag(720), "720p")
        self.assertEqual(tag(480), "SD")
        self.assertIsNone(tag())                                   # no video check, no quality in the name
        # the video check wins over the name
        self.assertEqual(tag(720, folder="Pixels 2160p", file="Pixels.2160p.mkv"), "720p")

    def test_year_unknown_and_low_confidence(self):
        u = make_unit("2018 Tomb Raider 1080p", ["2018.Tomb.Raider.1080p.mkv"])
        ids = {u.id: ident(u, "2018 Tomb Raider", None, key="unit:" + u.id, confidence="low")}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        item = item_for(layout, u.id)
        self.assertEqual(item.target_folder, "2018 Tomb Raider [1080p]")
        self.assertTrue(any("year unknown" in n for n in item.notes))
        moves = ops_for(ops, "move", u.id)
        self.assertTrue(moves)
        self.assertTrue(all(o.status == "review" for o in moves))

    def test_missing_identity_falls_back_to_names(self):
        c = "Traveling Pants Collection"
        u = make_unit(c + "/The.Sisterhood.of.the.Traveling.Pants.2.2008.BluRay.720P.AC3.x264-CHD",
                      ["the.sisterhood.of.the.traveling.pants.2.2008.720p.mkv"], container=c)
        v = make_unit(c + "/The Sisterhood of the Traveling Pants (2005)",
                      ["The Sisterhood of the Traveling Pants (2005).mkv"], container=c)
        layout, ops, colls = run_plan(self, make_scan([u, v]), {})
        item = item_for(layout, u.id)
        self.assertEqual(item.target_folder,
                         "Traveling Pants/The Sisterhood of the Traveling Pants 2 (2008) [720p]")
        self.assertEqual(list(colls), ["Traveling Pants"])
        self.assertIn(c, [o.src for o in ops if o.op == "rmdir_if_empty"])
        self.assertTrue(all(o.status == "review" for o in ops_for(ops, "move")))

    def test_loose_video_in_root_gets_a_folder(self):
        u = make_unit("", ["Pixels.2015.1080p.BluRay.x264.mkv", "Pixels.2015.1080p.BluRay.x264.srt"])
        ids = {u.id: ident(u, "Pixels", 2015)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        moves = move_map(ops)
        self.assertEqual(moves["Pixels.2015.1080p.BluRay.x264.mkv"],
                         "Pixels (2015) [1080p]/Pixels (2015) [1080p].mkv")
        self.assertEqual(moves["Pixels.2015.1080p.BluRay.x264.srt"],
                         "Pixels (2015) [1080p]/Pixels (2015) [1080p].srt")
        self.assertEqual(ops_for(ops, "rmdir_if_empty"), [])
        self.assertEqual(item_for(layout, u.id).current_folder, "")


class ContainerTest(unittest.TestCase):
    def test_harry_potter_container_with_trailing_space(self):
        c = "Harry Potter "
        a_dir = c + "/Harry Potter And The Sorcerers Stone (2001) [2160p] [4K] [BluRay] [5.1] [YTS.MX]"
        b_dir = c + "/Harry Potter And The Chamber Of Secrets (2002) [2160p] [4K] [BluRay] [5.1] [YTS.MX]"
        a = make_unit(a_dir, ["Harry.Potter.And.The.Sorcerers.Stone.2001.2160p.4K.BluRay.x265.10bit.AAC5.1-[YTS.MX].mkv",
                              "www.YTS.MX.jpg", "YIFYStatus.com.txt"], container=c)
        b = make_unit(b_dir, ["Harry.Potter.And.The.Chamber.Of.Secrets.2002.2160p.4K.BluRay.x265.10bit.AAC5.1-[YTS.MX].mkv",
                              "www.YTS.MX.jpg", "YTSProxies.com.txt"], container=c)
        ids = {a.id: ident(a, "Harry Potter and the Philosopher's Stone", 2001, collection="Harry Potter"),
               b.id: ident(b, "Harry Potter and the Chamber of Secrets", 2002, collection="Harry Potter")}
        scan = make_scan([a, b], loose=[loose(c + "/.DS_Store")])
        layout, ops, colls = run_plan(self, scan, ids)
        self.assertEqual(list(colls), ["Harry Potter"])
        self.assertEqual(item_for(layout, a.id).target_folder,
                         "Harry Potter/Harry Potter and the Philosopher's Stone (2001) [4K]")
        self.assertEqual(move_map(ops)[b.videos[0].relpath],
                         "Harry Potter/Harry Potter and the Chamber of Secrets (2002) [4K]/"
                         "Harry Potter and the Chamber of Secrets (2002) [4K].mkv")
        rmdirs = [o.src for o in ops if o.op == "rmdir_if_empty"]
        self.assertIn(c, rmdirs)
        self.assertEqual(rmdirs[-1], c)                       # the container goes last
        self.assertIn(a_dir, rmdirs)
        ds = [o for o in ops if o.op == "to_holding" and o.src == c + "/.DS_Store"]
        self.assertEqual(len(ds), 1)
        self.assertEqual((ds[0].category, ds[0].status, ds[0].unit_id), ("junk", "auto", None))
        self.assertEqual([o.dst for o in ops if o.op == "mkdir"][0], "Harry Potter")

    def test_existing_collection_folder_is_reused(self):
        x1 = make_unit("X-Men/X-Men.Days.of.Future.Past.2014.The.Rogue.Cut.1080p.BluRay.AC3.x264-ETRG",
                       ["X-Men.Days.of.Future.Past.2014.The.Rogue.Cut.1080p.BluRay.AC3.x264-ETRG.mp4",
                        "X-Men.Days.of.Future.Past.2014.The.Rogue.Cut.1080p.sample.mkv"],
                       container="X-Men")
        x2 = make_unit("X Men 2 (2003) 1080p", ["X Men 2 (2003) 1080p.mp4", "X Men 2 (2003) 1080p.srt"])
        ids = {x1.id: ident(x1, "X-Men: Days of Future Past", 2014, edition="Rogue Cut",
                            collection="X-Men"),
               x2.id: ident(x2, "X2", 2003, collection="X-Men")}
        scan = make_scan([x1, x2], loose=[loose("X-Men/.DS_Store"), loose("X-Men/poster.jpg", 300_000)])
        layout, ops, colls = run_plan(self, scan, ids)
        mkdirs = [o.dst for o in ops if o.op == "mkdir"]
        self.assertNotIn("X-Men", mkdirs)   # already there
        self.assertIn("X-Men/X-Men - Days of Future Past (2014) {edition-Rogue Cut} [1080p]", mkdirs)
        self.assertEqual(item_for(layout, x2.id).target_folder, "X-Men/X2 (2003) [1080p]")
        self.assertNotIn("X-Men", [o.src for o in ops if o.op == "rmdir_if_empty"])
        self.assertIn(x1.folder_relpath, [o.src for o in ops if o.op == "rmdir_if_empty"])
        sample = [o for o in ops if o.op == "to_holding" and "sample" in o.src]
        self.assertEqual([(o.category, o.status) for o in sample], [("sample", "auto")])


class RemovalTest(unittest.TestCase):
    def _dup_scan(self, status: str):
        keep = make_unit("Alien (1979) 2160p", ["Alien (1979) 2160p.mkv"], tier=2160)
        drop = make_unit("Alien.1979.720p.BluRay.x264-GRP",
                         ["Alien.1979.720p.BluRay.x264-GRP.mkv", "Alien.1979.720p-poster.jpg",
                          "www.YTS.MX.jpg", ".DS_Store", "Sample/alien-sample.mkv"], tier=720)
        key = "imdb:tt0078748"
        ids = {keep.id: ident(keep, "Alien", 1979, key=key), drop.id: ident(drop, "Alien", 1979, key=key)}
        group = DuplicateGroup(key + "|", "Alien", 1979, None, key,
                               [Member(keep.id, "keep", "best copy (4K)"),
                                Member(drop.id, "remove", "720p copy; a 4K copy is kept")],
                               keep.id, status)
        return keep, drop, ids, group

    def test_duplicate_folder_goes_to_holding_as_one(self):
        for status in ("auto", "review"):
            keep, drop, ids, group = self._dup_scan(status)
            layout, ops, _c = run_plan(self, make_scan([keep, drop]), ids, [group])
            mine = [o for o in ops if o.unit_id == drop.id]
            self.assertEqual(len(mine), 1, mine)
            op = mine[0]
            self.assertEqual((op.op, op.src, op.dst, op.category, op.status),
                             ("to_holding", drop.folder_relpath, drop.folder_relpath, "duplicate", status))
            self.assertEqual(op.size_bytes, drop.all_bytes)
            self.assertIn("720p copy", op.reason)
            self.assertNotIn(drop.id, [i.unit_id for i in layout])

    def test_keeper_takes_over_the_removed_folder_name(self):
        # The removed copy's folder already has the keeper's tidy name (with its quality tag).
        keep = make_unit("Alien 1979 2160p", ["Alien 1979 2160p.mkv"], tier=2160)
        drop = make_unit("Alien (1979) [4K]", ["Alien (1979) [4K].mkv", "poster.jpg"], tier=2160)
        key = "imdb:tt0078748"
        ids = {keep.id: ident(keep, "Alien", 1979, key=key), drop.id: ident(drop, "Alien", 1979, key=key)}
        group = DuplicateGroup(key + "|", "Alien", 1979, None, key,
                               [Member(keep.id, "keep", "best"), Member(drop.id, "remove", "worse 4K copy")],
                               keep.id, "auto")
        layout, ops, _c = run_plan(self, make_scan([keep, drop]), ids, [group])
        self.assertEqual(item_for(layout, keep.id).target_folder, "Alien (1979) [4K]")
        self.assertEqual((ops[0].op, ops[0].src), ("to_holding", "Alien (1979) [4K]"))
        self.assertIn("Alien (1979) [4K]", [o.dst for o in ops if o.op == "mkdir"])

    def test_last_copy_is_never_removed(self):
        a = make_unit("Alien (1979) 2160p", ["Alien (1979) 2160p.mkv"], tier=2160)
        b = make_unit("Alien (1979) 720p", ["Alien (1979) 720p.mkv"], tier=720)
        key = "imdb:tt0078748"
        ids = {a.id: ident(a, "Alien", 1979, key=key), b.id: ident(b, "Alien", 1979, key=key)}
        # the keeper itself is removed by a second (inconsistent) group
        g1 = DuplicateGroup(key + "|", "Alien", 1979, None, key,
                            [Member(a.id, "keep", "best"), Member(b.id, "remove", "720p copy")], a.id, "auto")
        g2 = DuplicateGroup(key + "|x", "Alien", 1979, None, key,
                            [Member(b.id, "keep", "best"), Member(a.id, "remove", "odd")], b.id, "auto")
        layout, ops, _c = run_plan(self, make_scan([a, b]), ids, [g1, g2])
        held = [o for o in ops if o.op == "to_holding"]
        self.assertEqual(len(held), 1)                     # one copy always stays
        self.assertEqual(len(layout), 1)
        self.assertNotEqual(held[0].unit_id, layout[0].unit_id)
        # a group without a keeper removes nothing
        g3 = DuplicateGroup(key + "|", "Alien", 1979, None, key,
                            [Member(b.id, "remove", "720p copy")], None, "auto")
        layout, ops, _c = run_plan(self, make_scan([a, b]), ids, [g3])
        self.assertFalse(any(o.op == "to_holding" for o in ops))

    def test_shared_folder_duplicate_holds_only_its_files(self):
        folder = "Lion King the Trilogy 1-3"
        a = make_unit(folder, ["The Lion King (1994).mkv", "The Lion King (1994).srt"], shared=True)
        b = make_unit(folder, ["The Lion King 2 (1998).mkv"], shared=True)
        other = make_unit("The Lion King (1994) 1080p", ["The Lion King (1994) 1080p.mkv"], tier=1080)
        ids = {a.id: ident(a, "The Lion King", 1994, key="imdb:tt0110357"),
               other.id: ident(other, "The Lion King", 1994, key="imdb:tt0110357"),
               b.id: ident(b, "The Lion King II: Simba's Pride", 1998)}
        group = DuplicateGroup("imdb:tt0110357|", "The Lion King", 1994, None, "imdb:tt0110357",
                               [Member(other.id, "keep", "best"), Member(a.id, "remove", "lower quality")],
                               other.id, "review")
        layout, ops, _c = run_plan(self, make_scan([a, b, other]), ids, [group])
        held = sorted(o.src for o in ops if o.op == "to_holding")
        self.assertEqual(held, sorted([folder + "/The Lion King (1994).mkv",
                                       folder + "/The Lion King (1994).srt"]))
        self.assertTrue(all(o.status == "review" for o in ops if o.op == "to_holding"))
        self.assertEqual(move_map(ops)[b.videos[0].relpath],
                         "The Lion King II - Simba's Pride (1998)/The Lion King II - Simba's Pride (1998).mkv")
        self.assertIn(folder, [o.src for o in ops if o.op == "rmdir_if_empty"])

    def test_junk_and_samples(self):
        u = make_unit("Wild Things (1998) [1080p] [BluRay] [5.1] [YTS.MX]",
                      ["Wild.Things.1998.1080p.BluRay.x264-[YTS.MX].mp4", "www.YTS.MX.jpg",
                       "YTSProxies.com.txt", ".DS_Store", "Wild.Things.1998.sample.mkv",
                       "Sample/wild.things.mkv"])
        ids = {u.id: ident(u, "Wild Things", 1998)}
        scan = make_scan([u], loose=[loose(".DS_Store", 825_348)])
        layout, ops, _c = run_plan(self, scan, ids)
        held = {o.src.rsplit("/", 1)[-1]: o for o in ops if o.op == "to_holding"}
        for name in ("www.YTS.MX.jpg", "YTSProxies.com.txt"):
            self.assertEqual((held[name].category, held[name].status), ("junk", "auto"))
        self.assertIn("download site", held["www.YTS.MX.jpg"].reason)
        self.assertEqual(held["wild.things.mkv"].category, "sample")
        self.assertEqual(held["Wild.Things.1998.sample.mkv"].category, "sample")
        ds = [o for o in ops if o.op == "to_holding" and o.src.endswith(".DS_Store")]
        self.assertEqual(len(ds), 2)
        self.assertTrue(all(o.category == "junk" and o.status == "auto" for o in ds))
        self.assertIn(u.folder_relpath + "/Sample", [o.src for o in ops if o.op == "rmdir_if_empty"])

    def test_low_quality_with_better_copy_and_alone(self):
        good = make_unit("Blade Runner (1982) 1080p", ["Blade Runner (1982) 1080p.mkv"], tier=1080)
        bad = make_unit("Blade Runner Final Cut (1982) 360p", ["Blade Runner Final Cut (1982) 360p.avi"],
                        tier=360, video_size=700 * MB)
        lonely = make_unit("Pixels (2015) 240p", ["Pixels (2015) 240p.avi"], tier=240)
        key = "imdb:tt0083658"
        ids = {good.id: ident(good, "Blade Runner", 1982, key=key),
               bad.id: ident(bad, "Blade Runner", 1982, key=key, edition="Final Cut"),
               lonely.id: ident(lonely, "Pixels", 2015)}
        flags = [QualityFlag(bad.id, "very_low_resolution", "360p (640x272)", "remove"),
                 QualityFlag(lonely.id, "very_low_resolution", "240p (320x240)", "replace")]
        layout, ops, _c = run_plan(self, make_scan([good, bad, lonely]), ids, flags=flags)
        bad_ops = ops_for(ops, unit_id=bad.id)
        self.assertEqual([(o.op, o.category, o.status) for o in bad_ops],
                         [("to_holding", "quality", "review")])
        self.assertIn("360p", bad_ops[0].reason)
        self.assertNotIn(bad.id, [i.unit_id for i in layout])
        self.assertFalse(any(o.op == "to_holding" for o in ops_for(ops, unit_id=lonely.id)))
        item = item_for(layout, lonely.id)
        self.assertTrue(any("very low quality" in n and "240p" in n for n in item.notes))
        self.assertEqual(item.target_folder, "Pixels (2015) [SD]")

    def test_remove_flag_without_a_better_copy_keeps_the_movie(self):
        lonely = make_unit("Pixels (2015) 240p", ["Pixels (2015) 240p.avi"], tier=240)
        ids = {lonely.id: ident(lonely, "Pixels", 2015)}
        flags = [QualityFlag(lonely.id, "very_low_resolution", "240p", "remove")]
        layout, ops, _c = run_plan(self, make_scan([lonely]), ids, flags=flags)
        self.assertFalse(any(o.op == "to_holding" for o in ops))
        self.assertEqual([i.unit_id for i in layout], [lonely.id])


class TidyAndCaseTest(unittest.TestCase):
    def test_already_tidy_unit_has_no_ops(self):
        u = make_unit("Alien (1979)", ["Alien (1979).mkv", "poster.jpg", "fanart.jpg", "Alien (1979).nfo",
                                       "Alien (1979).en.srt"])
        ids = {u.id: ident(u, "Alien", 1979)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        self.assertEqual(ops, [])
        item = item_for(layout, u.id)
        self.assertFalse(item.changed)
        self.assertEqual(item.target_folder, "Alien (1979)")
        self.assertEqual(item.missing_art, ["clearlogo", "clearart", "banner", "discart", "landscape"])

    def test_case_only_rename(self):
        u = make_unit("alien (1979)", ["Alien (1979).mkv", "poster.jpg"])
        ids = {u.id: ident(u, "Alien", 1979)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        self.assertEqual(move_map(ops), {"alien (1979)/Alien (1979).mkv": "Alien (1979)/Alien (1979).mkv",
                                         "alien (1979)/poster.jpg": "Alien (1979)/poster.jpg"})
        self.assertEqual(ops_for(ops, "mkdir"), [])
        self.assertEqual(ops_for(ops, "rmdir_if_empty"), [])
        item = item_for(layout, u.id)
        self.assertTrue(item.changed)
        self.assertTrue(any("capital letters" in n for n in item.notes))

    def test_extension_case_is_tidied(self):
        u = make_unit("Alien (1979)", ["Alien (1979).MKV"])
        ids = {u.id: ident(u, "Alien", 1979)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        self.assertEqual(move_map(ops), {"Alien (1979)/Alien (1979).MKV": "Alien (1979)/Alien (1979).mkv"})
        self.assertTrue(any("capital letters" in n for n in item_for(layout, u.id).notes))


class PartsAndVersionsTest(unittest.TestCase):
    def test_multi_part(self):
        u = make_unit("Gone with the Wind (1939)", ["Gone.With.The.Wind.1939.cd1.avi",
                                                    "Gone.With.The.Wind.1939.cd2.avi",
                                                    "Gone.With.The.Wind.1939.cd1.srt"])
        ids = {u.id: ident(u, "Gone with the Wind", 1939)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        item = item_for(layout, u.id)
        self.assertEqual(item.target_video_names, ["Gone with the Wind (1939) - pt1.avi",
                                                   "Gone with the Wind (1939) - pt2.avi"])
        self.assertEqual(move_map(ops)["Gone with the Wind (1939)/Gone.With.The.Wind.1939.cd1.srt"],
                         "Gone with the Wind (1939)/Gone with the Wind (1939) - pt1.srt")

    def test_two_kept_versions_share_a_folder(self):
        k4 = make_unit("Dune (2021) 2160p", tmm_folder("Dune (2021) 2160p", "Dune (2021) 2160p", ".mkv",
                                                        extra=["Dune (2021) 2160p.en.srt"], movieset=False),
                       tier=2160)
        hd = make_unit("Dune.2021.1080p.WEB", ["Dune.2021.1080p.WEB.mkv", "Dune.2021.1080p.WEB.nfo",
                                                ("poster.jpg", 900_000), "Dune.2021.1080p.WEB.en.srt"],
                       tier=1080)
        key = "imdb:tt1160419"
        ids = {k4.id: ident(k4, "Dune", 2021, key=key), hd.id: ident(hd, "Dune", 2021, key=key)}
        group = DuplicateGroup(key + "|", "Dune", 2021, None, key,
                               [Member(k4.id, "keep", "best"), Member(hd.id, "keep", "kept as the 1080p version")],
                               k4.id, "auto", flags=["4k_and_1080p"])
        layout, ops, _c = run_plan(self, make_scan([k4, hd]), ids, [group])
        moves = move_map(ops)
        # the folder carries the best copy's tag; each file says its own quality
        self.assertEqual(item_for(layout, k4.id).target_video_names, ["Dune (2021) - 4K.mkv"])
        self.assertEqual(item_for(layout, hd.id).target_video_names, ["Dune (2021) - 1080p.mkv"])
        self.assertEqual({i.target_folder for i in layout}, {"Dune (2021) [4K]"})
        self.assertEqual(moves[hd.nfos[0].relpath], "Dune (2021) [4K]/Dune (2021) - 1080p.nfo")
        self.assertEqual(moves[k4.nfos[0].relpath], "Dune (2021) [4K]/Dune (2021) - 4K.nfo")
        self.assertEqual(moves["Dune.2021.1080p.WEB/Dune.2021.1080p.WEB.en.srt"],
                         "Dune (2021) [4K]/Dune (2021) - 1080p.en.srt")
        # the bigger poster wins; the other one goes to holding
        self.assertEqual(moves["Dune.2021.1080p.WEB/poster.jpg"], "Dune (2021) [4K]/poster.jpg")
        held = [o for o in ops if o.op == "to_holding"]
        self.assertEqual([o.src for o in held], ["Dune (2021) 2160p/Dune (2021) 2160p-poster.jpg"])
        self.assertEqual(held[0].category, "cleanup")
        self.assertTrue(any("Plex versions" in n for n in item_for(layout, hd.id).notes))
        self.assertEqual(item_for(layout, hd.id).missing_art, [])


class CollisionTest(unittest.TestCase):
    def test_two_identities_same_folder_name(self):
        a = make_unit("The Thing (1982) 1080p", ["The Thing (1982) 1080p.mkv"])
        b = make_unit("The.Thing.1982.1080p", ["The.Thing.1982.1080p.mkv"])
        # Two different movies (different ids) of the same quality that would get the
        # same folder name. (A "name:the thing|1982" copy would count as the same movie
        # as the .nfo copy, see test_name_only_copy_shares_the_nfo_copys_folder.)
        ids = {a.id: ident(a, "The Thing", 1982, key="imdb:tt0084787"),
               b.id: ident(b, "The Thing", 1982, key="tmdb:999001", confidence="medium")}
        layout, ops, _c = run_plan(self, make_scan([a, b]), ids)
        folders = {i.unit_id: i.target_folder for i in layout}
        self.assertEqual(sorted(folders.values()),
                         ["The Thing (1982) (2) [1080p]", "The Thing (1982) [1080p]"])
        second = next(i for i in layout if " (2) " in i.target_folder)
        self.assertTrue(any('" (2)" was added' in n for n in second.notes))

    def test_different_quality_needs_no_number(self):
        # The quality tag already tells two different movies with one title and year apart.
        a = make_unit("The Thing (1982) 1080p", ["The Thing (1982) 1080p.mkv"])
        b = make_unit("The.Thing.1982.720p", ["The.Thing.1982.720p.mkv"])
        ids = {a.id: ident(a, "The Thing", 1982, key="imdb:tt0084787"),
               b.id: ident(b, "The Thing", 1982, key="tmdb:999001", confidence="medium")}
        layout, ops, _c = run_plan(self, make_scan([a, b]), ids)
        self.assertEqual(sorted(i.target_folder for i in layout),
                         ["The Thing (1982) [1080p]", "The Thing (1982) [720p]"])
        self.assertFalse(any("was added" in n for i in layout for n in i.notes))

    def test_name_only_copy_shares_the_nfo_copys_folder(self):
        # decide.py joins a name-only copy to the .nfo copy with the same title and
        # year; when both are kept (the 1080p version next to a 4K copy), they share
        # one folder and the .nfo copy's collection.
        uhd = make_unit("Top Gun (1986) 2160p", ["Top Gun (1986) 2160p.mkv"], tier=2160)
        fhd = make_unit("Top Gun (1986) 1080p", ["Top.Gun.1986.1080p.BluRay.x264-[YTS.MX].mkv"],
                        tier=1080)
        nfo_ident = ident(uhd, "Top Gun", 1986, key="imdb:tt0092099", collection="Top Gun")
        name_ident = ident(fhd, "Top Gun", 1986, key="name:top gun|1986", confidence="medium")
        name_ident.source = "name-folder"
        maverick = make_unit("Top Gun - Maverick (2022)", ["Top Gun - Maverick (2022).mkv"])
        ids = {uhd.id: nfo_ident, fhd.id: name_ident,
               maverick.id: ident(maverick, "Top Gun - Maverick", 2022, key="imdb:tt1745960",
                                  collection="Top Gun")}
        group = DuplicateGroup(group_id="imdb:tt0092099|", title="Top Gun", year=1986, edition=None,
                               identity_key="imdb:tt0092099",
                               members=[Member(uhd.id, "keep", "best copy"),
                                        Member(fhd.id, "keep", "kept as the 1080p version")],
                               keeper_id=uhd.id, status="review", flags=["4k_and_1080p"])
        layout, ops, collections = run_plan(self, make_scan([uhd, fhd, maverick]), ids, [group],
                                            settings=Settings(keep_1080p_with_4k=True))
        self.assertEqual(item_for(layout, uhd.id).target_folder, "Top Gun/Top Gun (1986) [4K]")
        self.assertEqual(item_for(layout, fhd.id).target_folder, "Top Gun/Top Gun (1986) [4K]")
        self.assertEqual(sorted(item_for(layout, uhd.id).target_video_names + item_for(
            layout, fhd.id).target_video_names), ["Top Gun (1986) - 1080p.mkv", "Top Gun (1986) - 4K.mkv"])
        self.assertEqual(sorted(collections["Top Gun"]), sorted([uhd.id, fhd.id, maverick.id]))
        self.assertEqual(ids[fhd.id].key, "name:top gun|1986")      # the caller's identity is untouched

    def test_tidy_folder_keeps_its_name_in_a_collision(self):
        tidy = make_unit("The Thing (1982)", ["The Thing (1982).mkv"])
        other = make_unit("A The Thing 1982", ["The.Thing.1982.mkv"])
        ids = {tidy.id: ident(tidy, "The Thing", 1982, key="imdb:tt0084787"),
               other.id: ident(other, "The Thing", 1982, key="tmdb:1091")}
        layout, ops, _c = run_plan(self, make_scan([tidy, other]), ids)
        self.assertEqual(item_for(layout, tidy.id).target_folder, "The Thing (1982)")
        self.assertFalse(item_for(layout, tidy.id).changed)
        self.assertEqual(item_for(layout, other.id).target_folder, "The Thing (1982) (2)")

    def test_folder_names_the_scanner_skips_are_avoided(self):
        # no quality in the names, so the plain wanted name is "Incomplete" (a skipped name)
        u = make_unit("Incomplete WEBRip", ["Incomplete.WEBRip.mkv"])
        ids = {u.id: ident(u, "Incomplete", None, key="unit:inc", confidence="low")}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        self.assertEqual(item_for(layout, u.id).target_folder, "Incomplete (2)")

    def test_movie_and_collection_with_the_same_name(self):
        # the third copy has no quality in its names, so it wants the bare name "Rocky"
        units = [make_unit("Rocky (1976)", ["Rocky (1976).mkv"]),
                 make_unit("Rocky II (1979)", ["Rocky II (1979).mkv"]),
                 make_unit("Rocky Copy", ["Rocky Copy.mkv"])]
        ids = {units[0].id: ident(units[0], "Rocky", 1976, collection="Rocky"),
               units[1].id: ident(units[1], "Rocky II", 1979, collection="Rocky"),
               units[2].id: ident(units[2], "Rocky", None, key="unit:x", confidence="low")}
        layout, ops, colls = run_plan(self, make_scan(units), ids)
        self.assertEqual(item_for(layout, units[2].id).target_folder, "Rocky (2)")
        self.assertEqual(item_for(layout, units[0].id).target_folder, "Rocky/Rocky (1976)")


class SubtitleTest(unittest.TestCase):
    def test_subtitle_names(self):
        folder = "Movie (2010) 1080p"
        u = make_unit(folder, ["Movie (2010) 1080p.mkv", "Movie.en.forced.srt", "Movie (2010) 1080p.srt",
                               "Movie (2010) 1080p.eng.srt", "Subs/2_English.srt", "Subs/3_English.srt",
                               "Subs/Simplified.chi.srt", "Subs/Traditional.chi.srt",
                               "Subs/SDH.spa.HI.srt", "Subs/Mexico (SDH).spa.HI.srt",
                               "VobSub/Movie ID10 - fr-French_Forced.idx",
                               "VobSub/Movie ID10 - fr-French_Forced.sub",
                               "VobSub/Movie ID11 - en-English.idx", "VobSub/Movie ID11 - en-English.sub",
                               "Subs/2_Klingon.srt"])
        ids = {u.id: ident(u, "Movie", 2010)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        new = "Movie (2010) [1080p]"
        m = {k[len(folder) + 1:]: v[len(new + "/"):] for k, v in move_map(ops).items()}
        self.assertEqual(m["Movie.en.forced.srt"], new + ".en.forced.srt")
        self.assertEqual(m["Movie (2010) 1080p.srt"], new + ".srt")
        en = sorted(v for k, v in m.items() if k.endswith("English.srt") or k.endswith(".eng.srt"))
        self.assertEqual(en, [new + ".2.en.srt", new + ".3.en.srt", new + ".en.srt"])
        self.assertEqual(sorted([m["Subs/Simplified.chi.srt"], m["Subs/Traditional.chi.srt"]]),
                         [new + ".Traditional.zh.srt", new + ".zh.srt"])
        self.assertEqual(sorted([m["Subs/SDH.spa.HI.srt"], m["Subs/Mexico (SDH).spa.HI.srt"]]),
                         [new + ".2.es.sdh.srt", new + ".es.sdh.srt"])
        self.assertEqual(m["VobSub/Movie ID10 - fr-French_Forced.idx"], new + ".fr.forced.idx")
        self.assertEqual(m["VobSub/Movie ID10 - fr-French_Forced.sub"], new + ".fr.forced.sub")
        idx, sub = m["VobSub/Movie ID11 - en-English.idx"], m["VobSub/Movie ID11 - en-English.sub"]
        self.assertEqual(idx[:-4], sub[:-4])                # the pair keeps one stem
        self.assertTrue(idx.endswith(".en.idx"))
        self.assertEqual(m["Subs/2_Klingon.srt"], new + ".2_Klingon.srt")
        # every new name reads back with the right language
        for src, dst in m.items():
            if "Klingon" in src or dst == new + ".srt" or src.endswith(".mkv"):
                continue
            self.assertIsNotNone(names.subtitle_info(dst)[0], dst)
        rmdirs = {o.src for o in ops if o.op == "rmdir_if_empty"}
        self.assertEqual(rmdirs, {folder + "/Subs", folder + "/VobSub", folder})

    def test_subtitles_outside_subtitle_folders_keep_their_place(self):
        folder = "21 & Over (2013) 720p"
        u = make_unit(folder, ["21 & Over (2013) 720p.mp4", "21 & Over (2013) 720p.srt",
                               "Plex Versions/Custom_ Universal TV 57/21 & Over (2013).mp4",
                               "Plex Versions/Custom_ Universal TV 57/21 & Over (2013).11592.srt",
                               "Extras/Gag Reel.en.srt"])
        ids = {u.id: ident(u, "21 & Over", 2013)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        m = move_map(ops)
        new = "21 & Over (2013) [720p]/"
        self.assertEqual(m[folder + "/21 & Over (2013) 720p.srt"], new + "21 & Over (2013) [720p].srt")
        for rel in ("Plex Versions/Custom_ Universal TV 57/21 & Over (2013).mp4",
                    "Plex Versions/Custom_ Universal TV 57/21 & Over (2013).11592.srt",
                    "Extras/Gag Reel.en.srt"):
            self.assertEqual(m[folder + "/" + rel], new + rel)
        self.assertEqual(item_for(layout, u.id).target_video_names, ["21 & Over (2013) [720p].mp4"])

    def test_title_words_are_not_languages(self):
        u = make_unit("Dutch (1991)", ["Dutch (1991).mkv", "Dutch (1991).srt", "Dutch (1991).eng.srt",
                                       "Subs/2_Dutch.srt"])
        ids = {u.id: ident(u, "Dutch", 1991)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        m = move_map(ops)
        self.assertNotIn("Dutch (1991)/Dutch (1991).srt", m)          # stays: no language in the name
        self.assertEqual(m["Dutch (1991)/Dutch (1991).eng.srt"], "Dutch (1991)/Dutch (1991).en.srt")
        self.assertEqual(m["Dutch (1991)/Subs/2_Dutch.srt"], "Dutch (1991)/Dutch (1991).nl.srt")
        # a movie titled like a language, with no year
        v = make_unit("Dutch", ["Dutch.mkv", "Dutch.srt"])
        ids = {v.id: ident(v, "Dutch", None, key="unit:dutch", confidence="low")}
        layout, ops, _c = run_plan(self, make_scan([v]), ids)
        self.assertEqual(ops, [])

    def test_guess_subtitle_language(self):
        self.assertEqual(guess_subtitle_language("2_English.srt"), ("en", []))
        self.assertEqual(guess_subtitle_language("Movie.eng.forced.srt"), ("en", ["forced"]))
        self.assertEqual(guess_subtitle_language("X ID12 - en-English_Forced.idx"), ("en", ["forced"]))
        self.assertEqual(guess_subtitle_language("Movie Night with Ben.srt"), (None, []))
        self.assertEqual(guess_subtitle_language("Movie.2010.1080p.srt"), (None, []))


class LeftAloneTest(unittest.TestCase):
    def test_disc_structure_and_partial_downloads(self):
        disc = make_unit("Old Movie (1990) DVD", ["VIDEO_TS/VTS_01_1.VOB", "VIDEO_TS/VIDEO_TS.IFO",
                                                  "www.YTS.MX.jpg"], disc=True)
        ids = {disc.id: ident(disc, "Old Movie", 1990)}
        partials = [make_entry("Pending Files/New.Movie.2024.mkv.part", 3 * GB, "Pending Files"),
                    make_entry("New Movie (2024)/New.Movie.2024.mkv.part", 2 * GB, "New Movie (2024)")]
        scan = make_scan([disc], partials=[partials[1]],
                         skipped=[SkippedDir("Pending Files", "download folder", 3 * GB, 1)])
        layout, ops, _c = run_plan(self, scan, ids)
        self.assertEqual(ops, [])
        item = item_for(layout, disc.id)
        self.assertFalse(item.changed)
        self.assertEqual(item.target_folder, disc.folder_relpath)
        self.assertTrue(any("disc" in n for n in item.notes))

    def test_partial_inside_a_movie_folder_stays(self):
        u = make_unit("Pixels 1080p", ["Pixels 1080p.mkv"])
        part = make_entry("Pixels 1080p/Pixels.2015.2160p.mkv.part", GB, "Pixels 1080p")
        ids = {u.id: ident(u, "Pixels", 2015)}
        layout, ops, _c = run_plan(self, make_scan([u], partials=[part]), ids)
        self.assertNotIn(part.relpath, [o.src for o in ops])
        self.assertEqual(ops_for(ops, "rmdir_if_empty"), [])
        self.assertTrue(any("unfinished download" in n for n in item_for(layout, u.id).notes))

    def test_unit_inside_a_skipped_folder(self):
        u = make_unit(".deletedByTMM/Pixels 1080p", ["Pixels 1080p.mkv"])
        ids = {u.id: ident(u, "Pixels", 2015)}
        scan = make_scan([u], skipped=[SkippedDir(".deletedByTMM", "tinyMediaManager trash", GB, 1)])
        layout, ops, _c = run_plan(self, scan, ids)
        self.assertEqual(ops, [])
        self.assertFalse(item_for(layout, u.id).changed)

    def test_empty_dirs_are_cleaned_up(self):
        u = make_unit("Pixels (2015)", ["Pixels (2015).mkv"])
        ids = {u.id: ident(u, "Pixels", 2015)}
        layout, ops, _c = run_plan(self, make_scan([u], empty=["Android/data/cache/", "Old Stuff/"]), ids)
        self.assertEqual([o.src for o in ops],
                         ["Android/data/cache", "Android/data", "Android", "Old Stuff"])
        self.assertTrue(all(o.category == "cleanup" or o.reason == organize.R_OLD_DIR for o in ops))


class LeftoverFolderTest(unittest.TestCase):
    def test_folder_with_only_a_sample_and_subtitles_goes_to_holding(self):
        u = make_unit("Pixels (2015)", ["Pixels (2015).mkv"])
        ids = {u.id: ident(u, "Pixels", 2015)}
        left = [loose("Old Movie (1999)/Old.Movie.1999.sample.mkv", 30 * MB),
                loose("Old Movie (1999)/Old.Movie.1999.en.srt", 80_000),
                loose("Old Movie (1999)/Subs/Old.Movie.1999.fr.srt", 80_000)]
        self.assertEqual([e.kind for e in left], [Kind.SAMPLE, Kind.SUBTITLE, Kind.SUBTITLE])
        layout, ops, _c = run_plan(self, make_scan([u], loose=left), ids)
        mine = [o for o in ops if _under(o.src or o.dst, "Old Movie (1999)")]
        self.assertEqual(len(mine), 1, mine)                   # one operation for the whole folder
        op = mine[0]
        self.assertEqual((op.op, op.src, op.dst, op.category, op.status, op.unit_id),
                         ("to_holding", "Old Movie (1999)", "Old Movie (1999)", "leftover", "auto", None))
        self.assertEqual(op.size_bytes, 30 * MB + 2 * 80_000)
        self.assertIn("no movie", op.reason)
        self.assertEqual([i.unit_id for i in layout], [u.id])

    def test_folder_with_an_unfinished_movie_download_stays(self):
        u = make_unit("Pixels (2015)", ["Pixels (2015).mkv"])
        ids = {u.id: ident(u, "Pixels", 2015)}
        part = make_entry("New Movie (2024)/New.Movie.2024.mkv.part", 2 * GB, "New Movie (2024)")
        self.assertEqual(part.kind, Kind.PARTIAL)
        left = [loose("New Movie (2024)/New.Movie.2024.sample.mkv", 30 * MB),
                loose("New Movie (2024)/New.Movie.2024.en.srt", 80_000)]
        layout, ops, _c = run_plan(self, make_scan([u], partials=[part], loose=left), ids)
        self.assertEqual([o for o in ops if _under(o.src or o.dst, "New Movie (2024)")], [])

    def test_folder_whose_only_movie_is_a_removed_copy_is_not_leftover(self):
        # Like "Scary Movie [Quadrilogy]" in the real listing: a container with one
        # movie folder (a duplicate removal that needs review) and some download junk.
        # The container must not go to holding as "leftover" (auto) around the review copy.
        c = "Scary Movie [Quadrilogy]"
        keep = make_unit("Scary Movie 2 (2001) 1080p", ["Scary Movie 2 (2001) 1080p.mkv"], tier=1080)
        drop = make_unit(c + "/Scary Movie 2 (2001)", ["Scary.Movie.2.720p.mkv", "Scary.Movie.2.720p.nfo"],
                         container=c, tier=720)
        key = "imdb:tt0257106"
        ids = {keep.id: ident(keep, "Scary Movie 2", 2001, key=key),
               drop.id: ident(drop, "Scary Movie 2", 2001, key=key)}
        group = DuplicateGroup(key + "|", "Scary Movie 2", 2001, None, key,
                               [Member(keep.id, "keep", "best"), Member(drop.id, "remove", "720p copy")],
                               keep.id, "review")
        scan = make_scan([keep, drop], loose=[loose(c + "/AhaShare.com.txt", 59), loose(c + "/.DS_Store")])
        layout, ops, _c = run_plan(self, scan, ids, [group])   # check_plan: no nested holds
        held = {o.src: (o.category, o.status) for o in ops if o.op == "to_holding"}
        self.assertEqual(held[drop.folder_relpath], ("duplicate", "review"))
        self.assertNotIn(c, held)


class ArtworkAndExtrasTest(unittest.TestCase):
    def test_missing_art_and_odd_files(self):
        u = make_unit("Scary Movie 2 (2001)", ["Scary.Movie.2.2001.mkv", "folder.jpg", "Scary.Movie.2.2001-logo.png",
                                               "Screenshots/shot (1).png", "Extras/Making Of.mkv",
                                               "Scary.Movie.2.2001-trailer.mkv", "How to play HEVC.txt",
                                               "extrafanart/fanart1.jpg"])
        ids = {u.id: ident(u, "Scary Movie 2", 2001)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        m = move_map(ops)
        self.assertEqual(m["Scary Movie 2 (2001)/folder.jpg"], "Scary Movie 2 (2001)/poster.jpg")
        self.assertEqual(m["Scary Movie 2 (2001)/Scary.Movie.2.2001-logo.png"], "Scary Movie 2 (2001)/clearlogo.png")
        # pictures in sub-folders, unknown pictures, extras and other files keep their names
        for kept in ("Screenshots/shot (1).png", "Extras/Making Of.mkv", "Scary.Movie.2.2001-trailer.mkv",
                     "How to play HEVC.txt", "extrafanart/fanart1.jpg"):
            self.assertNotIn("Scary Movie 2 (2001)/" + kept, m)
        self.assertEqual(item_for(layout, u.id).missing_art,
                         ["fanart", "clearart", "banner", "discart", "landscape"])

    def test_two_pictures_of_one_type(self):
        u = make_unit("Alien (1979)", ["Alien (1979).mkv", ("poster.jpg", 100), ("Alien (1979)-poster.png", 900)])
        ids = {u.id: ident(u, "Alien", 1979)}
        layout, ops, _c = run_plan(self, make_scan([u]), ids)
        self.assertEqual(move_map(ops), {"Alien (1979)/Alien (1979)-poster.png": "Alien (1979)/poster.png"})
        held = [o for o in ops if o.op == "to_holding"]
        self.assertEqual([(o.src, o.category) for o in held], [("Alien (1979)/poster.jpg", "cleanup")])
        self.assertTrue(item_for(layout, u.id).changed)    # a picture gets a new name
        self.assertEqual(item_for(layout, u.id).target_video_names, ["Alien (1979).mkv"])


# ---------------------------------------------------------------------------
# Real listing (skipped when the private fixture is missing)
# ---------------------------------------------------------------------------

def _load_listing() -> List[Tuple[str, int]]:
    rows = []
    with open(REAL_LISTING, encoding="utf-8") as fh:
        next(fh, None)
        for line in fh:
            line = line.rstrip("\n")
            if line:
                relpath, size, _mtime = line.rsplit("\t", 2)
                rows.append((relpath, int(size)))
    return rows


def _crude_scan(rows: List[Tuple[str, int]], settings: Settings) -> ScanResult:
    """A rough stand-in for scan.py over the listing (only for invariants and stats)."""
    patterns = [re.compile(p) for p in settings.skip_dir_patterns]
    skipped, files_by_top, root_files, empty = set(), collections.defaultdict(list), [], []
    for relpath, size in rows:
        parts = relpath.rstrip("/").split("/")
        dir_parts = parts if relpath.endswith("/") else parts[:-1]
        hit = next((i for i, p in enumerate(dir_parts) if any(r.search(p) for r in patterns)), None)
        if hit is not None:
            skipped.add("/".join(parts[: hit + 1]))
            continue
        if relpath.endswith("/"):
            empty.append(relpath)
        elif len(parts) == 1:
            root_files.append((relpath, size))
        else:
            files_by_top[parts[0]].append((relpath, size))
    file_dirs = {r.rsplit("/", 1)[0] for r, _s in rows if not r.endswith("/") and "/" in r}
    all_dirs = set()
    for d in file_dirs:
        all_dirs.update(["/".join(d.split("/")[:i]) for i in range(1, d.count("/") + 2)])
    scan = ScanResult(root="/listing", skipped_dirs=[SkippedDir(s, "skipped") for s in sorted(skipped)],
                      empty_dirs=[e for e in empty if e.rstrip("/") not in all_dirs])
    for relpath, size in root_files:
        entry = make_entry(relpath, size, "")
        if entry.kind == Kind.VIDEO:
            scan.units.append(_crude_unit("", [(relpath, size)], None))
        else:
            scan.loose_files.append(entry)
    for top, files in sorted(files_by_top.items()):
        direct = [(r, s) for r, s in files if r.count("/") == 1]
        if any(make_entry(r, s, top).kind == Kind.VIDEO for r, s in direct):
            scan.units.extend(_crude_units_for(top, files, None, scan))
            continue
        subs = collections.defaultdict(list)
        for r, s in files:
            if r.count("/") == 1:
                entry = make_entry(r, s, top)
                (scan.partial_downloads if entry.kind == Kind.PARTIAL else scan.loose_files).append(entry)
            else:
                subs[top + "/" + r.split("/")[1]].append((r, s))
        for folder, sub_files in sorted(subs.items()):
            scan.units.extend(_crude_units_for(folder, sub_files, top, scan))
    scan.units.sort(key=lambda u: u.id)
    return scan


def _crude_units_for(folder, files, container, scan) -> List[MovieUnit]:
    entries = [make_entry(r, s, folder) for r, s in files]
    partial = [e for e in entries if e.kind == Kind.PARTIAL]
    scan.partial_downloads.extend(partial)
    entries = [e for e in entries if e.kind != Kind.PARTIAL]
    mains = [e for e in entries if e.kind == Kind.VIDEO and e.relpath.count("/") == folder.count("/") + 1]
    if not mains:
        scan.loose_files.extend(entries)
        return []
    groups = collections.defaultdict(list)
    for e in mains:
        groups[names.strip_part_marker(os.path.splitext(e.name)[0])[0].casefold()].append(e)
    keys = sorted(groups)
    units = []
    for i, key in enumerate(keys):
        mine = groups[key] + ([e for e in entries if e not in mains] if i == 0 else [])
        units.append(_crude_unit(folder, [(e.relpath, e.size) for e in mine], container,
                                 shared=len(keys) > 1))
    return units


def _crude_unit(folder, files, container, shared=False) -> MovieUnit:
    rel = [(r[len(folder) + 1:] if folder else r, s) for r, s in files]
    unit = make_unit(folder, rel, container=container, shared=shared)
    return unit


def _crude_identities(units: List[MovieUnit]) -> Tuple[Dict[str, Identity], List[DuplicateGroup]]:
    ids = {}
    by_key = collections.defaultdict(list)
    for u in units:
        parsed = u.parsed_folder if (u.parsed_folder and u.parsed_folder.year) else u.parsed_file
        key = "name:{}|{}".format(parsed.norm_title, parsed.year) if parsed.year else "unit:" + u.id
        coll = u.container_relpath.strip() if u.container_relpath else None
        ids[u.id] = Identity(key, parsed.title, parsed.year, parsed.edition, collection=coll,
                             confidence=parsed.confidence)
        by_key[(key, parsed.edition)].append(u)
    groups = []
    for (key, edition), members in sorted(by_key.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        if len(members) < 2:
            continue
        def q(u):
            label = (u.parsed_file.quality or u.parsed_folder.quality if u.parsed_folder else "") or ""
            return int(label[:-1]) if label[:-1].isdigit() else 0
        ordered = sorted(members, key=lambda u: (-q(u), u.id))
        mem = [Member(ordered[0].id, "keep", "best copy")] + [
            Member(u.id, "remove", "lower quality copy") for u in ordered[1:]]
        groups.append(DuplicateGroup(key + "|" + (edition or ""), ids[ordered[0].id].title, None,
                                     edition, key, mem, ordered[0].id, "review"))
    return ids, groups


class RealListingTest(unittest.TestCase):
    """Runs the planner over a rough scan of the real library listing."""

    @classmethod
    def setUpClass(cls):
        if not os.path.exists(REAL_LISTING):
            raise unittest.SkipTest("private real_listing.tsv is not available")
        cls.rows = _load_listing()

    def test_whole_library_plan(self):
        settings = Settings()
        scan = _crude_scan(self.rows, settings)
        ids, groups = _crude_identities(scan.units)
        start = time.time()
        result = plan_layout(scan, ids, groups, [], settings)
        took = time.time() - start
        check_plan(self, scan, ids, groups, [], settings, result)
        layout, ops, colls = result
        kinds = collections.Counter((o.op, o.category) for o in ops)
        print("\n[real listing] units={} kept={} groups={} collections={} plan_time={:.2f}s".format(
            len(scan.units), len(layout), len(groups), len(colls), took))
        print("[real listing] collections: " + ", ".join(
            "{} ({})".format(k, len(v)) for k, v in sorted(colls.items())))
        print("[real listing] ops: " + ", ".join(
            "{}/{}={}".format(k[0], k[1], n) for k, n in sorted(kinds.items())))
        print("[real listing] layout changed={} unchanged={} with notes={} missing_art={}".format(
            sum(i.changed for i in layout), sum(not i.changed for i in layout),
            sum(bool(i.notes) for i in layout), sum(bool(i.missing_art) for i in layout)))
        self.assertLess(took, 60)
        self.assertTrue(any(k == "Harry Potter" for k in colls))

    def test_subtitle_names_over_the_listing(self):
        subs = [r for r, _s in self.rows if os.path.splitext(r)[1].lower() in (".srt", ".sub", ".idx", ".ass")
                and not r.startswith(".")]
        plain = sum(1 for r in subs if names.subtitle_info(r.rsplit("/", 1)[-1])[0])
        guessed = sum(1 for r in subs if guess_subtitle_language(r.rsplit("/", 1)[-1])[0])
        print("\n[real listing] subtitle files={} language found by names.subtitle_info={} "
              "with organize fallbacks={}".format(len(subs), plain, guessed))
        self.assertGreaterEqual(guessed, plain)


if __name__ == "__main__":
    unittest.main()
