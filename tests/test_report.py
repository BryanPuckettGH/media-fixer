"""Tests for plexfixer.report (report.html, plan.json, duplicates.csv).

The Plan is built by hand (report.py depends only on models.py), with the
kinds of movies the real library has: a 1080p vs 720p duplicate, a 4K + 1080p
+ 720p group that needs a look, a tie, a duration mismatch, a possible
duplicate, a 240p movie, an unreadable file, junk and sample files,
collections (Harry Potter with its trailing-space folder, X-Men, Top Gun,
Kung Fu Panda), a movie that needs an online lookup, unfinished downloads and
tinyMediaManager's trash.

Set PLEXFIXER_KEEP_SAMPLE_REPORT=1 to keep the sample report folder that one
test prints (it is deleted otherwise).
"""
import builtins
import csv
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from unittest import mock

from plexfixer import report
from plexfixer.fsview import ListingFS, join_rel
from plexfixer.models import (
    ART_BASENAMES, IMAGE_EXTS, NFO_EXTS, VIDEO_EXTS, WANTED_ART, DuplicateGroup, FileEntry,
    Identity, Kind, LayoutItem, Member, MovieUnit, Operation, Plan, ProbeInfo, QualityFlag,
    ScanResult, Settings, SkippedDir,
)

HERE = os.path.dirname(os.path.abspath(__file__))
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")

GB = 1000 ** 3
MB = 1000 ** 2
ROOT = "/Users/demo/Media Library/Movies"
CREATED = "2026-11-07T17:56:03"
SCRIPT_TITLE = 'The <script>& "Quoted" Movie'


# ---------------------------------------------------------------------------
# Plan builders
# ---------------------------------------------------------------------------

def fe(relpath, size, kind, art_type=None):
    return FileEntry(relpath=relpath, name=relpath.rsplit("/", 1)[-1], size=size,
                     mtime=1_700_000_000.0, kind=kind, art_type=art_type)


def probe(w, h, tier, label, minutes, mbps, codec="h264", hdr=None):
    return ProbeInfo(ok=True, width=w, height=h, duration_s=minutes * 60.0, video_codec=codec,
                     bit_rate=int(mbps * 1e6), tier=tier, tier_label=label, hdr=hdr,
                     container="matroska")


def unit(folder, video, size, pr, container=None, art=(), nfo=False, junk=(), samples=(),
         shared=False):
    """A MovieUnit; art is [(name, size, art_type)], junk/samples are [(name, size)]."""
    rel = join_rel(folder, video)
    u = MovieUnit(id=rel, folder_relpath=folder, container_relpath=container,
                  videos=[fe(rel, size, Kind.VIDEO)], probe=pr, shared_folder=shared)
    u.artwork = [fe(join_rel(folder, n), s, Kind.ARTWORK, t) for n, s, t in art]
    if nfo:
        u.nfos = [fe(join_rel(folder, os.path.splitext(video)[0] + ".nfo"), 6_000, Kind.NFO)]
    u.junk = [fe(join_rel(folder, n), s, Kind.JUNK) for n, s in junk]
    u.samples = [fe(join_rel(folder, n), s, Kind.SAMPLE) for n, s in samples]
    return u


def ident(key, title, year, collection=None, confidence="high", source="nfo", notes=()):
    return Identity(key=key, title=title, year=year, collection=collection,
                    confidence=confidence, source=source, notes=list(notes))


def tmm_art(stem, *types):
    sizes = {"poster": 410_000, "fanart": 920_000, "clearlogo": 61_000, "clearart": 140_000,
             "banner": 90_000, "discart": 380_000, "landscape": 300_000}
    ext = {"clearlogo": ".png", "clearart": ".png", "discart": ".png"}
    return [("{}-{}{}".format(stem, t, ext.get(t, ".jpg")), sizes[t], t) for t in types]


def build_units():
    U = {}
    U["kfp3"] = unit("Kung Fu Panda 3 (2016) 1080p", "Kung Fu Panda 3 (2016) 1080p.mkv",
                     int(5.2 * GB), probe(1920, 1080, 1080, "1080p", 95, 9.8),
                     art=tmm_art("Kung Fu Panda 3 (2016) 1080p", "poster", "fanart", "clearlogo"),
                     nfo=True)
    U["kfp3_720"] = unit("Kung Fu Panda 3 (2016) 720p",
                         "Kung.Fu.Panda.3.2016.720p.BluRay.x264-[YTS.AG].mp4", int(1.1 * GB),
                         probe(1280, 544, 720, "720p", 95, 2.1), junk=[("www.YTS.AG.jpg", 52_000)])
    U["kfp1"] = unit("Kung Fu Panda (2008)", "Kung Fu Panda (2008).mkv", int(4.1 * GB),
                     probe(1920, 816, 1080, "1080p", 92, 6.0))
    U["tg4k"] = unit("Top Gun Maverick (2022) [2160p] [4K] [WEB] [5.1] [YTS.MX]",
                     "Top.Gun.Maverick.2022.2160p.4K.WEB.x265.10bit.AAC5.1-[YTS.MX].mkv",
                     int(22.4 * GB), probe(3840, 1600, 2160, "4K", 131, 25.1, "hevc", "HDR10"),
                     junk=[("www.YTS.MX.jpg", 53_000), ("YTSProxies.com.txt", 604)])
    U["tg1080"] = unit("Top Gun Maverick (2022) 1080p", "Top Gun Maverick (2022) 1080p.mp4",
                       int(3.2 * GB), probe(1920, 800, 1080, "1080p", 131, 3.3))
    U["tg720"] = unit("Top.Gun.Maverick.2022.720p.WEBRip.x264",
                      "Top.Gun.Maverick.2022.720p.WEBRip.x264.mkv", int(1.4 * GB),
                      probe(1280, 536, 720, "720p", 131, 1.4))
    U["tg86"] = unit("Top Gun (1986) 1080p", "Top Gun (1986) 1080p.mkv", int(6.0 * GB),
                     probe(1920, 816, 1080, "1080p", 110, 7.2))
    U["bm1"] = unit("A Beautiful Mind (2001) 1080p", "A Beautiful Mind (2001) 1080p.mkv",
                    int(8.3 * GB), probe(1920, 1040, 1080, "1080p", 135, 8.1),
                    art=tmm_art("A Beautiful Mind (2001) 1080p", "poster", "fanart"), nfo=True)
    U["bm2"] = unit("A.Beautiful.Mind.2001.1080p.BluRay.x264",
                    "A.Beautiful.Mind.2001.1080p.BluRay.x264.mkv", int(8.0 * GB),
                    probe(1920, 1040, 1080, "1080p", 135, 7.9))
    U["dune"] = unit("Dune (1984) 1080p", "Dune (1984) 1080p.mkv", int(9.1 * GB),
                     probe(1920, 816, 1080, "1080p", 137, 8.8))
    U["dune_tv"] = unit("Dune 1984 Extended TV 720p", "Dune.1984.720p.mkv", int(4.4 * GB),
                        probe(1280, 544, 720, "720p", 177, 3.3))
    U["im1"] = unit("Iron Man 1 (2008)", "Iron Man 1 (2008).mp4", int(2.0 * GB),
                    probe(1920, 800, 1080, "1080p", 126, 2.1))
    U["im"] = unit("Iron Man (2008) 1080p", "Iron Man (2008) 1080p.mkv", int(7.9 * GB),
                   probe(1920, 800, 1080, "1080p", 126, 8.4), nfo=True)
    U["notld"] = unit("Night of the Living Dead (1968) 240p",
                      "Night.of.the.Living.Dead.1968.240p.avi", 350 * MB,
                      probe(320, 240, 240, "240p", 96, 0.49, "mpeg4"))
    U["ff"] = unit("Fantastic Four 2015 1080p BluRay x264 DTS-JYK",
                   "Fantastic.Four.2015.1080p.BluRay.x264.DTS-JYK.mkv", 812 * MB,
                   ProbeInfo(ok=False, error="Invalid data found when processing input"))
    hp1_dir = "Harry Potter /Harry Potter and the Sorcerer's Stone (2001)"
    U["hp1"] = unit(hp1_dir, "Harry Potter and the Sorcerer's Stone (2001).mkv", int(9.4 * GB),
                    probe(1920, 800, 1080, "1080p", 152, 8.2), container="Harry Potter ",
                    art=tmm_art("Harry Potter and the Sorcerer's Stone (2001)", "poster", "fanart")
                    + [("movieset-poster.jpg", 500_000, "movieset-poster")], nfo=True)
    hp7 = ("Harry.Potter.And.The.Deathly.Hallows.Part.1.2010.2160p.4K.BluRay.x265.10bit.HDR."
           "AAC5.1-[YTS.MX]")
    U["hp7"] = unit("Harry Potter /" + hp7, hp7 + ".mkv", int(21.0 * GB),
                    probe(3840, 1600, 2160, "4K", 146, 19.2, "hevc", "HDR10"),
                    container="Harry Potter ",
                    art=tmm_art(hp7, "poster", "fanart", "clearlogo", "clearart", "banner",
                                "discart", "landscape")
                    + [("movieset-poster.jpg", 480_000, "movieset-poster")], nfo=True)
    U["xm1"] = unit("X-Men", "X-Men.2000.1080p.mkv", int(4.4 * GB),
                    probe(1920, 800, 1080, "1080p", 104, 5.6), shared=True)
    U["xm7"] = unit("X-Men", "xmen.days.of.future.past.2014.1080p.mkv", int(5.1 * GB),
                    probe(1920, 800, 1080, "1080p", 132, 5.2), shared=True)
    U["xm2"] = unit("X Men 2 (2003) 1080p", "X Men 2 (2003) 1080p.mkv", int(5.0 * GB),
                    probe(1920, 816, 1080, "1080p", 134, 5.0))
    U["pixels"] = unit("Pixels 1080p", "Pixels.mkv", int(2.2 * GB),
                       probe(1920, 800, 1080, "1080p", 105, 2.8))
    U["script"] = unit(SCRIPT_TITLE + " (1999) 1080p", SCRIPT_TITLE + " (1999) 1080p.mkv",
                       int(3.0 * GB), probe(1920, 1080, 1080, "1080p", 101, 4.0))
    U["script_sd"] = unit(SCRIPT_TITLE + " (1999) 480p", "the.script.movie.1999.480p.avi",
                          700 * MB, probe(720, 480, 480, "480p", 101, 0.9, "mpeg4"))
    sis = "The.Sisterhood.of.the.Traveling.Pants.2.2008.BluRay.720P.AC3.x264-CHD"
    U["sis"] = unit(sis, sis.lower() + ".mkv", int(4.4 * GB),
                    probe(1280, 720, 720, "720p", 119, 4.9),
                    samples=[("Sample/sample-" + sis.lower() + ".mkv", 45 * MB)])
    return U


def build_identities(U):
    hp = "Harry Potter"
    return {
        U["kfp3"].id: ident("imdb:tt2267968", "Kung Fu Panda 3", 2016, "Kung Fu Panda"),
        U["kfp3_720"].id: ident("imdb:tt2267968", "Kung Fu Panda 3", 2016, "Kung Fu Panda"),
        U["kfp1"].id: ident("imdb:tt0441773", "Kung Fu Panda", 2008, "Kung Fu Panda"),
        U["tg4k"].id: ident("imdb:tt1745960", "Top Gun: Maverick", 2022, "Top Gun"),
        U["tg1080"].id: ident("imdb:tt1745960", "Top Gun: Maverick", 2022, "Top Gun"),
        U["tg720"].id: ident("imdb:tt1745960", "Top Gun: Maverick", 2022, "Top Gun"),
        U["tg86"].id: ident("imdb:tt0092099", "Top Gun", 1986, "Top Gun"),
        U["bm1"].id: ident("imdb:tt0268978", "A Beautiful Mind", 2001),
        U["bm2"].id: ident("imdb:tt0268978", "A Beautiful Mind", 2001),
        U["dune"].id: ident("imdb:tt0087182", "Dune", 1984),
        U["dune_tv"].id: ident("imdb:tt0087182", "Dune", 1984),
        U["im1"].id: ident("name:iron man 1|2008", "Iron Man 1", 2008, source="name-folder"),
        U["im"].id: ident("imdb:tt0371746", "Iron Man", 2008),
        U["notld"].id: ident("name:night of the living dead|1968", "Night of the Living Dead",
                             1968, source="name-folder"),
        U["ff"].id: ident("name:fantastic four|2015", "Fantastic Four", 2015,
                          confidence="medium", source="name-folder"),
        U["hp1"].id: ident("imdb:tt0241527", "Harry Potter and the Sorcerer's Stone", 2001, hp),
        U["hp7"].id: ident("imdb:tt0926084", "Harry Potter and the Deathly Hallows Part 1", 2010,
                           hp),
        U["xm1"].id: ident("name:xmen|2000", "X-Men", 2000, "X-Men", source="name-file",
                           confidence="medium"),
        U["xm7"].id: ident("imdb:tt1877832", "X-Men: Days of Future Past", 2014, "X-Men"),
        U["xm2"].id: ident("imdb:tt0290334", "X2", 2003, "X-Men"),
        U["pixels"].id: ident("unit:" + U["pixels"].id, "Pixels", None, confidence="low",
                              source="name-folder"),
        U["script"].id: ident("name:the script quoted movie|1999", SCRIPT_TITLE, 1999,
                              source="name-folder"),
        U["script_sd"].id: ident("name:the script quoted movie|1999", SCRIPT_TITLE, 1999,
                                 source="name-folder"),
        U["sis"].id: ident("name:the sisterhood of the traveling pants 2|2008",
                           "The Sisterhood of the Traveling Pants 2", 2008, source="name-folder",
                           confidence="medium"),
    }


def build_groups(U):
    def g(group_id, title, year, members, status, flags=(), kind="duplicate"):
        keeper = next((uid for uid, act, _ in members if act == "keep"), None)
        reclaim = sum(next(u for u in U.values() if u.id == uid).all_bytes
                      for uid, act, _ in members if act == "remove")
        return DuplicateGroup(group_id=group_id, title=title, year=year, edition=None,
                              identity_key=group_id.split("|")[0],
                              members=[Member(uid, act, why) for uid, act, why in members],
                              keeper_id=keeper, status=status, kind=kind, flags=list(flags),
                              reclaim_bytes=reclaim)
    return [
        g("imdb:tt2267968|", "Kung Fu Panda 3", 2016, [
            (U["kfp3_720"].id, "remove", "720p copy; a 1080p copy is kept"),
            (U["kfp3"].id, "keep", "best copy: 1080p"),
        ], "auto"),
        g("imdb:tt1745960|", "Top Gun: Maverick", 2022, [
            (U["tg4k"].id, "keep", "best copy: 4K"),
            (U["tg1080"].id, "remove", "1080p copy; a 4K copy is kept"),
            (U["tg720"].id, "remove", "720p copy; a 4K copy is kept"),
        ], "review", ["4k_and_1080p"]),
        g("imdb:tt0268978|", "A Beautiful Mind", 2001, [
            (U["bm1"].id, "keep", "same 1080p quality; this folder has more artwork"),
            (U["bm2"].id, "remove", "same 1080p quality and almost the same bitrate "
                                     "(7.9 vs 8.1 Mb/s)"),
        ], "review", ["tie"]),
        g("imdb:tt0087182|", "Dune", 1984, [
            (U["dune"].id, "keep", "best copy: 1080p"),
            (U["dune_tv"].id, "remove", "720p copy; a 1080p copy is kept"),
        ], "review", ["duration_mismatch"]),
        g("name:the script quoted movie|1999|", SCRIPT_TITLE, 1999, [
            (U["script"].id, "keep", "best copy: 1080p"),
            (U["script_sd"].id, "remove", "480p copy; a 1080p copy is kept"),
        ], "auto"),
        g("imdb:tt0371746||possible|{}|{}".format(U["im"].id, U["im1"].id), "Iron Man", 2008, [
            (U["im"].id, "review", "very similar name, same year and length"),
            (U["im1"].id, "review", "very similar name, same year and length"),
        ], "review", kind="possible"),
    ]


def build_quality_flags(U):
    return [
        QualityFlag(U["notld"].id, "very_low_resolution", "240p (320x240) is below 480p",
                    "replace"),
        QualityFlag(U["ff"].id, "unreadable",
                    "ffprobe could not read it: Invalid data found when processing input",
                    "review"),
    ]


# (unit key, collection, target folder name) for every kept movie
LAYOUT = [
    ("kfp3", "Kung Fu Panda", "Kung Fu Panda 3 (2016)"),
    ("kfp1", "Kung Fu Panda", "Kung Fu Panda (2008)"),
    ("tg4k", "Top Gun", "Top Gun - Maverick (2022)"),
    ("tg86", "Top Gun", "Top Gun (1986)"),
    ("bm1", None, "A Beautiful Mind (2001)"),
    ("dune", None, "Dune (1984)"),
    ("im1", None, "Iron Man 1 (2008)"),
    ("im", None, "Iron Man (2008)"),
    ("notld", None, "Night of the Living Dead (1968)"),
    ("ff", None, "Fantastic Four (2015)"),
    ("hp1", "Harry Potter", "Harry Potter and the Sorcerer's Stone (2001)"),
    ("hp7", "Harry Potter", "Harry Potter and the Deathly Hallows Part 1 (2010)"),
    ("xm1", "X-Men", "X-Men (2000)"),
    ("xm7", "X-Men", "X-Men - Days of Future Past (2014)"),
    ("xm2", "X-Men", "X2 (2003)"),
    ("pixels", None, "Pixels"),
    ("script", None, "The <script>& 'Quoted' Movie (1999)"),
    ("sis", None, "The Sisterhood of the Traveling Pants 2 (2008)"),
]


def build_layout_and_ops(U, identities, groups):
    """LayoutItems plus organize-style Operations (mkdir, move, to_holding, rmdir)."""
    layout, ops, collections = [], [], {}
    removed = {m.unit_id for g in groups for m in g.members if m.action == "remove"}
    for key, coll, name in LAYOUT:
        u, idn = U[key], identities[U[key].id]
        target = join_rel(coll or "", name)
        ext = os.path.splitext(u.videos[0].name)[1]
        video_name = name + ext
        changed = target != u.folder_relpath or video_name != u.videos[0].name
        have = {a.art_type for a in u.artwork}
        notes = ["year unknown"] if idn.year is None else []
        layout.append(LayoutItem(u.id, idn.title, idn.year, None, coll, u.folder_relpath, target,
                                 [video_name], changed, [a for a in WANTED_ART if a not in have],
                                 notes))
        if coll:
            collections.setdefault(coll, []).append(u.id)
        if not changed:
            continue
        ops.append(Operation("mkdir", None, target, "new movie folder", u.id))
        ops.append(Operation("move", u.videos[0].relpath, join_rel(target, video_name),
                             "tidy name", u.id, u.videos[0].size))
        for nfo in u.nfos:
            ops.append(Operation("move", nfo.relpath, join_rel(target, name + ".nfo"),
                                 "tidy name", u.id, nfo.size))
        for art in u.artwork:
            art_ext = os.path.splitext(art.name)[1]
            if art.art_type == "movieset-poster":
                dst = join_rel(coll, "poster" + art_ext)
                if key == "hp1":
                    ops.append(Operation("move", art.relpath, dst, "collection artwork", u.id,
                                         art.size, category="artwork"))
                else:
                    ops.append(Operation("to_holding", art.relpath, art.relpath,
                                         "duplicate collection artwork", u.id, art.size,
                                         category="cleanup"))
                continue
            ops.append(Operation("move", art.relpath,
                                 join_rel(target, ART_BASENAMES[art.art_type] + art_ext),
                                 "standard artwork name", u.id, art.size, category="artwork"))
        for junk in u.junk:
            ops.append(Operation("to_holding", junk.relpath, junk.relpath,
                                 "advert from a download site", u.id, junk.size,
                                 category="junk"))
        for sample in u.samples:
            ops.append(Operation("to_holding", sample.relpath, sample.relpath, "sample clip",
                                 u.id, sample.size, category="sample"))
        if not u.shared_folder:
            ops.append(Operation("rmdir_if_empty", u.folder_relpath, None, "old folder", u.id))
    for g in groups:
        for m in g.members:
            if m.action == "remove":
                u = next(x for x in U.values() if x.id == m.unit_id)
                ops.append(Operation("to_holding", u.folder_relpath, u.folder_relpath,
                                     "duplicate copy", u.id, u.all_bytes, g.status, "duplicate"))
                # organize might also list junk inside a removed folder: must not count twice
                for junk in u.junk:
                    ops.append(Operation("to_holding", junk.relpath, junk.relpath,
                                         "advert from a download site", u.id, junk.size,
                                         category="junk"))
    ops.append(Operation("to_holding", ".DS_Store", ".DS_Store", "macOS system file", None,
                         825_348, category="junk"))
    assert not (removed - {m.unit_id for g in groups for m in g.members})
    return layout, ops, collections


def build_plan():
    U = build_units()
    identities = build_identities(U)
    groups = build_groups(U)
    layout, ops, collections = build_layout_and_ops(U, identities, groups)
    partial = fe("Pending Files/Wonka.2023.1080p.WEBRip.x264.mkv.part", 734 * MB, Kind.PARTIAL)
    scan = ScanResult(
        root=ROOT,
        units=sorted(U.values(), key=lambda u: u.id),
        partial_downloads=[partial],
        skipped_dirs=[
            SkippedDir(".deletedByTMM", "tinyMediaManager trash", int(12.4 * GB), 1282),
            SkippedDir("Pending Files", "download folder", 734 * MB, 1),
        ],
        empty_dirs=["Old Stuff"],
        loose_files=[fe(".DS_Store", 825_348, Kind.SYSTEM), fe("notes.txt", 1_200, Kind.OTHER)],
        errors=["Could not read folder 'Locked Folder': permission denied"],
        total_files=212,
        total_bytes=sum(u.all_bytes for u in U.values()),
    )
    plan = Plan(root=ROOT, created_at=CREATED, settings=Settings(),
                holding_dir="/Users/demo/Media Library/_Plex Fixer Holding", scan=scan,
                identities=identities, groups=groups, quality_flags=build_quality_flags(U),
                layout=layout, operations=ops, collections=collections,
                needs_lookup=[U["pixels"].id])
    return plan, U


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class FormatTests(unittest.TestCase):
    def test_sizes_use_gb_from_one_gb_else_mb(self):
        self.assertEqual(report.format_size(5_200_000_000), "5.2 GB")
        self.assertEqual(report.format_size(1_000_000_000), "1.0 GB")
        self.assertEqual(report.format_size(999_600_000), "1.0 GB")
        self.assertEqual(report.format_size(850_000_000), "850 MB")
        self.assertEqual(report.format_size(4_200_000), "4.2 MB")
        self.assertEqual(report.format_size(604), "under 0.1 MB")
        self.assertEqual(report.format_size(0), "0 MB")
        self.assertEqual(report.format_size(-1), "unknown size")
        self.assertEqual(report.format_size(14_213_400_000_000), "14,213.4 GB")

    def test_bitrate_duration_codec(self):
        self.assertEqual(report.format_bitrate(9_812_345), "9.8 Mb/s")
        self.assertEqual(report.format_bitrate(None), "-")
        self.assertEqual(report.format_duration(7860), "2:11")
        self.assertEqual(report.format_duration(3599), "1:00")
        self.assertEqual(report.format_duration(42), "42 sec")
        self.assertEqual(report.format_duration(None), "-")
        self.assertEqual(report.format_codec("hevc"), "HEVC (H.265)")
        self.assertEqual(report.format_codec("weird"), "WEIRD")

    def test_resolution_text(self):
        self.assertEqual(report.format_resolution(probe(3840, 1600, 2160, "4K", 1, 1)),
                         "4K 3840×1600")
        self.assertEqual(report.format_resolution(ProbeInfo(ok=False, error="x")),
                         "Can't be read")
        self.assertEqual(report.format_resolution(None), "Not checked")
        self.assertIn("1080p", report.format_resolution(None, "1080p"))

    def test_search_key_and_date(self):
        self.assertEqual(report.search_key("X-Men"), report.search_key("x men"))
        self.assertEqual(report.search_key("Amélie"), "amelie")
        self.assertEqual(report.format_date("2026-11-07T17:56:03"), ("November 7, 2026", "5:56 PM"))
        self.assertEqual(report.format_date("2026-01-02T00:05:00Z"), ("January 2, 2026", "12:05 AM"))
        self.assertEqual(report.format_date("not a date"), ("not a date", ""))

    def test_natural_sort_like_finder(self):
        names = ["X-Men 10", "x-men 2", "10 Things I Hate About You (1999)", "2012 (2009)",
                 "X² odd"]
        ordered = sorted(names, key=report._natural_key)     # "X²" must not crash int()
        self.assertEqual(ordered[:2], ["10 Things I Hate About You (1999)", "2012 (2009)"])
        self.assertLess(ordered.index("x-men 2"), ordered.index("X-Men 10"))
        self.assertLess(ordered.index("10 Things I Hate About You (1999)"),
                        ordered.index("2012 (2009)"))
        self.assertEqual(sorted(["Xanadu (1980)", "X2 (2003)", "X-Men (2000)", "École"],
                                key=report._natural_key),
                         ["École", "X-Men (2000)", "X2 (2003)", "Xanadu (1980)"])


class SummaryTests(unittest.TestCase):
    def test_numbers_have_no_double_counting(self):
        plan, U = build_plan()
        st = report.summarize(plan)
        auto_dups = U["kfp3_720"].all_bytes + U["script_sd"].all_bytes
        review_dups = (U["tg1080"].all_bytes + U["tg720"].all_bytes + U["bm2"].all_bytes
                       + U["dune_tv"].all_bytes)
        # junk inside kept Top Gun 4K folder + root .DS_Store + sample + spare set poster.
        # The www.YTS.AG.jpg inside the removed 720p Kung Fu Panda folder is NOT counted again.
        cleanup = 53_000 + 604 + 825_348 + 45 * MB + 480_000
        self.assertEqual(st["free_auto_bytes"], auto_dups + cleanup)
        self.assertEqual(st["free_review_bytes"], review_dups)
        self.assertEqual(st["duplicate_groups"], 5)
        self.assertEqual(st["duplicate_auto"], 2)
        self.assertEqual(st["duplicate_review"], 3)
        self.assertEqual(st["possible_groups"], 1)
        self.assertEqual(st["copies_to_remove"], 6)
        self.assertEqual(st["low_quality_movies"], 2)
        self.assertEqual(st["junk_files"], 4)     # 2 Top Gun + YTS.AG + .DS_Store
        self.assertEqual(st["sample_files"], 1)
        self.assertEqual(st["spare_artwork_files"], 1)
        self.assertEqual(st["collections"], 4)
        self.assertEqual(st["collection_names"], ["Harry Potter", "Kung Fu Panda", "Top Gun",
                                                  "X-Men"])
        self.assertEqual(st["needs_lookup"], 1)
        self.assertEqual(st["movies"], len(LAYOUT))
        self.assertEqual(st["folders_to_tidy"], len(LAYOUT) - 1)   # Iron Man 1 is unchanged


class WriteReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-report-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.plan, self.units = build_plan()
        self.parent = os.path.join(self.tmp, "parent")
        os.makedirs(self.parent)
        self.out = os.path.join(self.parent, "out")
        written = []
        real_open = builtins.open

        def recording_open(file, mode="r", *args, **kwargs):
            if any(c in mode for c in "wax+"):
                written.append(os.path.abspath(file))
            return real_open(file, mode, *args, **kwargs)

        with mock.patch("plexfixer.report.open", side_effect=recording_open, create=True), \
                mock.patch.object(report.os, "replace", wraps=os.replace) as replace:
            self.paths = report.write_report(self.plan, self.out)
        self.opened_for_write = written
        self.replaced = [os.path.abspath(c.args[1]) for c in replace.call_args_list]
        with open(self.paths["html"], encoding="utf-8") as fh:
            self.html = fh.read()

    def test_only_three_files_only_in_out_dir(self):
        self.assertEqual(set(self.paths), {"html", "json", "csv"})
        found = []
        for dirpath, _dirs, files in os.walk(self.parent):
            found.extend(os.path.join(dirpath, f) for f in files)
        expected = {os.path.join(self.out, n) for n in ("report.html", "plan.json",
                                                         "duplicates.csv")}
        self.assertEqual(set(found), expected)
        self.assertEqual({os.path.abspath(p) for p in self.paths.values()}, expected)
        out_prefix = os.path.abspath(self.out) + os.sep
        self.assertTrue(self.opened_for_write)
        for path in self.opened_for_write + self.replaced:
            self.assertTrue(path.startswith(out_prefix), path)

    def test_html_is_self_contained(self):
        html = self.html
        self.assertNotIn("<script src", html.lower())
        self.assertNotIn("<link", html.lower())
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertIsNone(re.search(r"(src|href)\s*=\s*[\"']?\s*(https?:)?//", html, re.I))
        self.assertIsNone(re.search(r"url\(", html))
        self.assertIsNone(re.search(r"@import", html))
        self.assertEqual(html.lower().count("<script"), 1)     # only our own inline script
        self.assertIn('<meta name="viewport" content="width=device-width, initial-scale=1">', html)
        self.assertIn("prefers-color-scheme:dark", html)

    def test_user_strings_are_escaped(self):
        html = self.html
        self.assertNotIn("<script>&", html)
        self.assertNotIn('"Quoted"', html)
        self.assertIn("The &lt;script&gt;&amp; &quot;Quoted&quot; Movie", html)
        self.assertIn("The &lt;script&gt;&amp; &#x27;Quoted&#x27; Movie (1999)", html)
        # every data-t attribute holds only normalised letters, digits and spaces
        for value in re.findall(r'data-t="([^"]*)"', html):
            self.assertRegex(value, r"^[^\s<>&\"']*( [^\s<>&\"']+)*$")

    def test_header_and_preview_note(self):
        self.assertIn("Plex Fixer report for <span class=\"lib\">Movies</span> - November 7, 2026",
                      self.html)
        self.assertIn("<title>Plex Fixer report for Movies - November 7, 2026</title>", self.html)
        self.assertIn("Nothing has been changed. This is a preview.", self.html)

    def test_every_section_heading_in_order(self):
        positions = []
        for title in report.SECTION_TITLES:
            self.assertIn(">{}".format(title), self.html, title)
            positions.append(self.html.index("<h2>{}".format(title)))
        self.assertEqual(positions, sorted(positions))

    def test_only_duplicates_section_starts_open(self):
        opened = re.findall(r'<details class="sec" id="([^"]+)" open>', self.html)
        self.assertEqual(opened, ["sec-duplicates"])
        closed = re.findall(r'<details class="sec" id="([^"]+)">', self.html)
        self.assertEqual(closed, ["sec-possible", "sec-quality", "sec-layout", "sec-junk",
                                  "sec-lookup", "sec-left"])
        self.assertIn('<section class="summary" id="sec-summary">', self.html)

    def test_summary_cards(self):
        for label in ("Space you could free", "Duplicate movies", "Very low quality",
                      "Junk &amp; sample files", "Folders to tidy", "Collection folders",
                      "Missing artwork", "Need online lookup"):
            self.assertIn(label, self.html)
        st = report.summarize(self.plan)
        self.assertIn(report.format_size(st["free_auto_bytes"]), self.html)
        self.assertIn("more if you approve the ones that need a look", self.html)

    def test_duplicate_cards(self):
        html = self.html
        self.assertIn('<span class="badge keep">KEEP</span>', html)
        self.assertIn('<span class="badge remove">REMOVE</span>', html)
        self.assertIn('<span class="badge check">CHECK</span>', html)
        self.assertIn("<strong>4K</strong> <span class=\"dim\">3840×1600</span>", html)
        self.assertIn("25.1 Mb/s", html)
        self.assertIn("HEVC (H.265)", html)
        self.assertIn("2:11", html)
        self.assertIn("22.4 GB", html)
        self.assertIn("720p copy; a 1080p copy is kept", html)
        self.assertIn(report.FLAG_TEXT["4k_and_1080p"], html)
        self.assertIn(report.FLAG_TEXT["duration_mismatch"], html)
        self.assertIn(report.FLAG_TEXT["tie"], html)
        self.assertIn(report.POSSIBLE_TEXT, html)
        self.assertIn('Kung Fu Panda 3 (2016) 720p/<span class="fn">'
                      'Kung.Fu.Panda.3.2016.720p.BluRay.x264-[YTS.AG].mp4</span>', html)
        # clear-cut groups come before the ones that need a look
        self.assertLess(html.index('id="dup-auto"'), html.index('id="dup-review"'))
        auto_part = html[html.index('id="dup-auto"'):html.index('id="dup-review"')]
        self.assertIn("Kung Fu Panda 3", auto_part)
        self.assertNotIn("Top Gun: Maverick", auto_part)

    def test_layout_tree(self):
        html = self.html
        tree = html[html.index('id="tree"'):]
        # collection folders first (A-Z), then movie folders (A-Z)
        order = ['<span class="nm">Harry Potter</span>', '<span class="nm">Kung Fu Panda</span>',
                 '<span class="nm">Top Gun</span>', '<span class="nm">X-Men</span>',
                 '<span class="nm">A Beautiful Mind (2001)</span>',
                 '<span class="nm">Dune (1984)</span>',
                 '<span class="nm">The Sisterhood of the Traveling Pants 2 (2008)</span>']
        idx = [tree.index(s) for s in order]
        self.assertEqual(idx, sorted(idx))
        # inside X-Men: X-Men (2000), X-Men - Days of Future Past (2014), X2 (2003)
        xm = [tree.index('<span class="nm">{}</span>'.format(n)) for n in
              ("X-Men (2000)", "X-Men - Days of Future Past (2014)", "X2 (2003)")]
        self.assertEqual(xm, sorted(xm))
        self.assertIn("was: <span class=\"path\">X Men 2 (2003) 1080p</span>", tree)
        self.assertIn('renamed from <span class="path">"Harry Potter "</span> '
                      '(extra space removed)', tree)
        self.assertIn('<span class="tag new">new folder</span>', tree)
        self.assertIn('<span class="tag">unchanged</span>', tree)
        self.assertIn("Year unknown", tree)
        # the files a movie folder will hold, with standard artwork names
        hp7 = tree[tree.index("Harry Potter and the Deathly Hallows Part 1 (2010)</span>"):]
        hp7 = hp7[:hp7.index("</details>")]
        for name in ("clearlogo.png", "discart.png", "fanart.jpg", "poster.jpg",
                     "Harry Potter and the Deathly Hallows Part 1 (2010).mkv",
                     "Harry Potter and the Deathly Hallows Part 1 (2010).nfo"):
            self.assertIn('<span class="nm">{}</span>'.format(name), hp7)
        self.assertNotIn("movieset-poster", hp7)
        # the one kept collection poster sits in the collection folder
        coll = tree[tree.index('<span class="nm">Harry Potter</span>'):]
        coll = coll[:coll.index('<span class="nm">Kung Fu Panda</span>')]
        self.assertIn('<li class="file"><span class="ico image"></span>'
                      '<span class="nm">poster.jpg</span></li></ul></details></li>', coll)

    def test_other_sections(self):
        html = self.html
        self.assertIn("240p (320x240) is below 480p", html)
        self.assertIn("REPLACE", html)
        self.assertIn("Can&#x27;t be read", html)
        self.assertIn("www.YTS.MX.jpg", html)
        self.assertIn("Sample clips", html)
        self.assertIn("Spare artwork", html)
        self.assertIn("Need an online lookup", html)
        self.assertIn("Best guess: Pixels", html)
        self.assertIn("Clear logo", html)
        self.assertIn("Unfinished downloads", html)
        self.assertIn("Wonka.2023.1080p.WEBRip.x264.mkv.part", html)
        self.assertIn("Emptying its trash would free 12.4 GB", html)
        self.assertIn(".deletedByTMM", html)
        self.assertIn("notes.txt", html)                 # loose file left alone
        self.assertIn("Old Stuff", html)                 # empty folder
        self.assertIn("permission denied", html)
        self.assertIn('<input id="q" type="search"', html)

    def test_plan_json(self):
        with open(self.paths["json"], encoding="utf-8") as fh:
            data = json.loads(fh.read())
        self.assertEqual(data["root"], ROOT)
        self.assertEqual(data["created_at"], CREATED)
        ids = [g["group_id"] for g in data["groups"]]
        self.assertEqual(ids, [g.group_id for g in self.plan.groups])
        self.assertEqual(len(data["groups"][1]["members"]), 3)
        self.assertIn(SCRIPT_TITLE, [g["title"] for g in data["groups"]])

    def test_duplicates_csv(self):
        with open(self.paths["csv"], encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], ["group", "title", "year", "edition", "action", "reason", "tier",
                                   "width", "height", "size_bytes", "bitrate", "codec",
                                   "duration_s", "relpath", "status"])
        members = sum(len(g.members) for g in self.plan.groups)
        self.assertEqual(len(rows) - 1, members)
        by_path = {r[13]: dict(zip(rows[0], r)) for r in rows[1:]}
        tg = by_path[self.units["tg4k"].id]
        self.assertEqual((tg["action"], tg["tier"], tg["width"], tg["height"], tg["status"]),
                         ("keep", "4K", "3840", "1600", "review"))
        self.assertEqual(tg["bitrate"], "25100000")
        self.assertEqual(tg["size_bytes"], str(int(22.4 * GB)))
        self.assertEqual(by_path[self.units["script_sd"].id]["title"], SCRIPT_TITLE)
        self.assertEqual(by_path[self.units["im1"].id]["action"], "review")

    def test_output_is_deterministic(self):
        other = os.path.join(self.tmp, "again")
        plan, _ = build_plan()
        paths = report.write_report(plan, other)
        for key in ("html", "json", "csv"):
            with open(self.paths[key], "rb") as a, open(paths[key], "rb") as b:
                self.assertEqual(a.read(), b.read(), key)


class SafetyTests(unittest.TestCase):
    def test_never_reads_the_clock(self):
        with open(report.__file__, encoding="utf-8") as fh:
            source = fh.read()
        for banned in ("now(", "today(", "time.time", "random"):
            self.assertNotIn(banned, source)

    def test_refuses_out_dir_inside_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = os.path.join(tmp, "Movies")
            os.makedirs(lib)
            plan, _ = build_plan()
            plan.root = lib
            with self.assertRaises(ValueError):
                report.write_report(plan, os.path.join(lib, "report"))
            with self.assertRaises(ValueError):
                report.write_report(plan, lib)
            self.assertEqual(os.listdir(lib), [])

    def test_render_error_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan, _ = build_plan()
            out = os.path.join(tmp, "out")
            with mock.patch.object(report, "render_csv", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    report.write_report(plan, out)
            self.assertFalse(os.path.exists(out))

    def test_odd_names_and_missing_data_do_not_crash(self):
        plan, U = build_plan()
        odd = "Bad\udcff\x07Name"          # undecodable byte + control char from a share
        plan.groups.append(DuplicateGroup(
            group_id="unit:gone|", title=odd, year=None, edition="Director's Cut",
            identity_key="unit:gone", members=[Member("gone/missing.mkv", "keep", "only copy"),
                                               Member(U["ff"].id, "weird", odd)],
            keeper_id=None, status="review", flags=["brand_new_flag"]))
        plan.quality_flags.append(QualityFlag("gone/missing.mkv", "mystery_problem", odd))
        plan.layout.append(LayoutItem("gone/missing.mkv", odd, None, None, None, "", "",
                                      [odd + ".mkv"], True))
        U["pixels"].probe = None
        with tempfile.TemporaryDirectory() as tmp:
            paths = report.write_report(plan, tmp)
            with open(paths["html"], encoding="utf-8") as fh:
                html = fh.read()
            with open(paths["json"], encoding="utf-8") as fh:
                data = json.load(fh)
        self.assertIn("Also noted: brand new flag.", html)
        self.assertIn("Mystery problem", html)
        self.assertIn("Director&#x27;s Cut", html)
        self.assertIn("Bad��Name", html)
        self.assertIn(odd, [g["title"] for g in data["groups"]])   # exact round trip
        self.assertIn("could not be checked", html)


class SampleReportTest(unittest.TestCase):
    def test_write_sample_report(self):
        plan, _ = build_plan()
        out = tempfile.mkdtemp(prefix="plexfixer-sample-report-")
        if not os.environ.get("PLEXFIXER_KEEP_SAMPLE_REPORT"):
            self.addCleanup(shutil.rmtree, out, True)
        paths = report.write_report(plan, out)
        sizes = ", ".join("{} {:,} bytes".format(os.path.basename(p), os.path.getsize(p))
                          for p in paths.values())
        print("\n[sample report] {} ({}){}".format(
            paths["html"], sizes,
            "" if os.environ.get("PLEXFIXER_KEEP_SAMPLE_REPORT") else " - removed after the test"))
        self.assertGreater(os.path.getsize(paths["html"]), 10_000)


# ---------------------------------------------------------------------------
# Stress test with the shape of the real library (test-only crude parsing)
# ---------------------------------------------------------------------------

_YEAR = re.compile(r"[(\[]?((?:19|20)\d\d)[)\]]?")


def crude_name(raw):
    """Very rough Title (Year) for the stress test only (names.py does this for real)."""
    text = raw
    if text.count(".") >= 3 and text.count(" ") < 2:
        text = text.replace(".", " ")
    years = [m for m in _YEAR.finditer(text) if m.start() > 0]
    if not years:
        return text.strip(), None
    m = years[-1]
    title = re.sub(r"[\s\-_(\[]+$", "", text[:m.start()]).strip()
    return (title or text.strip()), int(m.group(1))


def sanitize(name):
    name = name.replace(": ", " - ").replace(":", "-").replace("/", "-").replace('"', "'")
    return re.sub(r"[?*<>|]", "", name).strip().rstrip(".") or "_"


def listing_plan(fs):
    """Units, identities, layout and ops built from a real listing's folders."""
    units, layout, ops, identities = [], [], [], {}
    by_name = {}

    def add_unit(folder, entries, container):
        videos = [e for e in entries if not e.is_dir and os.path.splitext(e.name)[1].lower()
                  in VIDEO_EXTS and "sample" not in e.name.lower()]
        for video in videos:
            rel = join_rel(folder, video.name)
            u = MovieUnit(id=rel, folder_relpath=folder, container_relpath=container,
                          videos=[FileEntry(rel, video.name, video.size, video.mtime,
                                            Kind.VIDEO)], shared_folder=len(videos) > 1)
            for e in entries:
                if e.is_dir or e is video:
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                entry = FileEntry(join_rel(folder, e.name), e.name, e.size, e.mtime, Kind.OTHER)
                if e.name.lower().startswith("www.yts") or e.name == ".DS_Store":
                    entry.kind = Kind.JUNK
                    u.junk.append(entry)
                elif ext in IMAGE_EXTS:
                    entry.kind = Kind.ARTWORK
                    u.artwork.append(entry)
                elif ext in NFO_EXTS:
                    entry.kind = Kind.NFO
                    u.nfos.append(entry)
                elif ext not in VIDEO_EXTS:
                    u.other.append(entry)
            units.append(u)
            if len(videos) > 1:
                break      # shared folders: one unit is enough for the stress test

    for top in fs.listdir(""):
        if not top.is_dir or top.name.startswith("."):
            continue
        entries = fs.listdir(top.name)
        if any(not e.is_dir and os.path.splitext(e.name)[1].lower() in VIDEO_EXTS
               for e in entries):
            add_unit(top.name, entries, None)
        else:
            for sub in entries:
                if sub.is_dir:
                    sub_rel = join_rel(top.name, sub.name)
                    add_unit(sub_rel, fs.listdir(sub_rel), top.name)
    for u in units:
        raw = u.folder_relpath.rsplit("/", 1)[-1] if not u.shared_folder else \
            os.path.splitext(u.videos[0].name)[0]
        title, year = crude_name(raw)
        key = "name:{}|{}".format(report.search_key(title), year) if year else "unit:" + u.id
        coll = u.container_relpath.strip() if u.container_relpath else None
        identities[u.id] = Identity(key=key, title=title, year=year, collection=coll)
        by_name.setdefault(key, []).append(u)
        name = sanitize("{} ({})".format(title, year) if year else title)
        target = join_rel(coll or "", name)
        ext = os.path.splitext(u.videos[0].name)[1]
        changed = target != u.folder_relpath
        layout.append(LayoutItem(u.id, title, year, None, coll, u.folder_relpath, target,
                                 [name + ext], changed, ["clearlogo"] if not u.artwork else []))
        if changed:
            ops.append(Operation("move", u.videos[0].relpath, join_rel(target, name + ext),
                                 "tidy name", u.id, u.videos[0].size))
            for a in u.artwork + u.nfos + u.other:
                ops.append(Operation("move", a.relpath, join_rel(target, a.name), "move along",
                                     u.id, a.size))
        for j in u.junk:
            ops.append(Operation("to_holding", j.relpath, j.relpath, "junk", u.id, j.size,
                                 category="junk"))
    groups = []
    for key, members in sorted(by_name.items()):
        if len(members) < 2 or key.startswith("unit:"):
            continue
        members = sorted(members, key=lambda m: -m.video_bytes)
        groups.append(DuplicateGroup(
            group_id=key + "|", title=identities[members[0].id].title,
            year=identities[members[0].id].year, edition=None, identity_key=key,
            members=[Member(m.id, "keep" if i == 0 else "remove", "test grouping")
                     for i, m in enumerate(members)],
            keeper_id=members[0].id, status="auto",
            reclaim_bytes=sum(m.all_bytes for m in members[1:])))
    return units, identities, layout, ops, groups


class RealListingStressTest(unittest.TestCase):
    def test_real_listing_renders_fast_and_escaped(self):
        if not os.path.exists(REAL_LISTING):
            self.skipTest("private real listing not present")
        fs = ListingFS.from_tsv(REAL_LISTING)
        units, identities, layout, ops, groups = listing_plan(fs)
        collections = {}
        for item in layout:
            if item.collection:
                collections.setdefault(item.collection, []).append(item.unit_id)
        scan = ScanResult(root="/listing/Movies", units=sorted(units, key=lambda u: u.id),
                          total_files=len(units), total_bytes=sum(u.all_bytes for u in units))
        plan = Plan(root="/listing/Movies", created_at=CREATED, settings=Settings(),
                    holding_dir="/listing/_Plex Fixer Holding", scan=scan, identities=identities,
                    groups=groups, layout=layout, operations=ops, collections=collections)
        start = time.perf_counter()
        html = report.render_html(plan)
        elapsed = time.perf_counter() - start
        size = len(html.encode("utf-8"))
        print("\n[real listing] {} movie units, {} layout items, {} ops, {} crude test groups, "
              "{} collections -> report.html {:,} bytes in {:.2f}s".format(
                  len(units), len(layout), len(ops), len(groups), len(collections), size,
                  elapsed))
        self.assertGreater(len(layout), 1000)
        self.assertLess(elapsed, 20.0)
        self.assertLess(size, 16 * 1000 * 1000)
        self.assertEqual(html.lower().count("<script"), 1)
        self.assertNotIn("<link", html.lower())
        self.assertIsNone(re.search(r"(src|href)\s*=\s*[\"']?\s*(https?:)?//", html, re.I))
        for item in layout:
            name = item.target_folder.rsplit("/", 1)[-1]
            self.assertIn('<span class="nm">{}</span>'.format(report._e(name)), html, name)
        self.assertEqual(html.count('<li class="node movie'),
                         len({i.target_folder for i in layout}))
        with tempfile.TemporaryDirectory() as tmp:
            paths = report.write_report(plan, tmp)
            with open(paths["json"], encoding="utf-8") as fh:
                self.assertEqual(len(json.load(fh)["layout"]), len(layout))


if __name__ == "__main__":
    unittest.main()
