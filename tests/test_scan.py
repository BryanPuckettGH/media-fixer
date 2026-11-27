"""Tests for plexfixer.scan (read-only library walk -> ScanResult).

Almost every test runs on a ListingFS built from a few rows, so nothing real
is touched. One test builds a small temporary folder and scans it with RealFS
to prove the scan changes nothing. The last test scans the saved listing of the
real library (skipped when that private file is missing).
"""
import hashlib
import os
import re
import tempfile
import threading
import time
import unittest

from plexfixer import scan
from plexfixer.fsview import ListingFS, RealFS
from plexfixer.models import Kind, Settings, to_jsonable
from plexfixer.scan import scan_library

HERE = os.path.dirname(os.path.abspath(__file__))
NFO_DIR = os.path.join(HERE, "fixtures", "nfo")
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")
SCAN_SOURCE = os.path.join(os.path.dirname(HERE), "plexfixer", "scan.py")

MB = 1024 * 1024
GB = 1024 * MB
MTIME = 1_700_000_000.0


def fixture_nfo(name):
    with open(os.path.join(NFO_DIR, name), "rb") as fh:
        return fh.read()


def make_fs(rows, contents=None):
    """ListingFS from (relpath, size) rows; a relpath ending in "/" is an empty dir."""
    return ListingFS([(rel, size, MTIME) for rel, size in rows], contents=contents)


def run(fs, **settings):
    return scan_library(fs, Settings(**settings))


def unit_ids(result):
    return [u.id for u in result.units]


def by_id(result, uid):
    for unit in result.units:
        if unit.id == uid:
            return unit
    raise AssertionError(f"no unit {uid!r}; have {unit_ids(result)}")


def rels(entries):
    return [e.relpath for e in entries]


KFP = "Kung Fu Panda 3 (2016) 720p"
TMM_ART = ("poster.jpg", "fanart.jpg", "banner.jpg", "clearart.png", "clearlogo.png",
           "discart.png", "keyart.jpg", "landscape.jpg")


class NormalFolderTests(unittest.TestCase):
    def setUp(self):
        self.rows = [(f"{KFP}/{KFP}.mp4", 730 * MB), (f"{KFP}/{KFP}.nfo", 19645),
                     (f"{KFP}/{KFP}.eng.srt", 90_000),
                     (f"{KFP}/movieset-poster.jpg", 247_035),
                     (f"{KFP}/movieset-fanart.jpg", 146_147)]
        self.rows += [(f"{KFP}/{KFP}-{art}", 300_000) for art in TMM_ART]
        contents = {f"{KFP}/{KFP}.nfo": fixture_nfo("Kung_Fu_Panda_3_(2016)_720p.nfo")}
        self.result = run(make_fs(self.rows, contents))

    def test_one_unit_with_everything(self):
        r = self.result
        self.assertEqual(unit_ids(r), [f"{KFP}/{KFP}.mp4"])
        u = r.units[0]
        self.assertEqual(u.folder_relpath, KFP)
        self.assertIsNone(u.container_relpath)
        self.assertFalse(u.shared_folder)
        self.assertFalse(u.disc_structure)
        self.assertIsNone(u.probe)
        self.assertEqual([v.kind for v in u.videos], [Kind.VIDEO])
        self.assertEqual(u.videos[0].size, 730 * MB)
        self.assertEqual(u.videos[0].mtime, MTIME)
        art = sorted(a.art_type for a in u.artwork)
        self.assertEqual(art, sorted(["poster", "fanart", "banner", "clearart", "clearlogo",
                                      "discart", "keyart", "landscape", "movieset-poster",
                                      "movieset-fanart"]))
        self.assertEqual([(s.sub_lang, s.sub_flags) for s in u.subtitles], [("en", [])])
        self.assertEqual(rels(u.nfos), [f"{KFP}/{KFP}.nfo"])
        self.assertEqual(r.loose_files, [])
        self.assertEqual(r.errors, [])

    def test_names_and_nfo_are_parsed(self):
        u = self.result.units[0]
        self.assertEqual(u.parsed_folder.title, "Kung Fu Panda 3")
        self.assertEqual(u.parsed_folder.year, 2016)
        self.assertEqual(u.parsed_file.title, "Kung Fu Panda 3")
        self.assertEqual(u.nfo.imdb_id, "tt2267968")
        self.assertEqual(u.nfo.tmdb_id, 140300)
        self.assertEqual(u.nfo.set_name, "Kung Fu Panda Collection")
        self.assertIsNone(u.nfo.error)

    def test_totals_count_every_file(self):
        self.assertEqual(self.result.total_files, len(self.rows))
        self.assertEqual(self.result.total_bytes, sum(size for _rel, size in self.rows))
        self.assertEqual(self.result.root, "/listing")


class LayoutTests(unittest.TestCase):
    def test_collection_container(self):
        hp = "Harry Potter /Harry Potter And The Chamber Of Secrets (2002) [2160p] [YTS.MX]"
        video = "Harry.Potter.And.The.Chamber.Of.Secrets.2002.2160p.x265-[YTS.MX].mkv"
        fs = make_fs([(f"{hp}/{video}", 8 * GB), (f"{hp}/www.YTS.MX.jpg", 50_000),
                      ("Harry Potter /.DS_Store", 6148), ("Harry Potter /poster.jpg", 1000)])
        r = run(fs)
        u = by_id(r, f"{hp}/{video}")
        self.assertEqual(u.container_relpath, "Harry Potter ")
        self.assertEqual(u.folder_relpath, hp)
        self.assertEqual(rels(u.junk), [f"{hp}/www.YTS.MX.jpg"])
        self.assertEqual(rels(r.loose_files), ["Harry Potter /.DS_Store", "Harry Potter /poster.jpg"])
        self.assertEqual([f.art_type for f in r.loose_files], [None, "poster"])

    def test_loose_video_in_root(self):
        fs = make_fs([("Movie.2010.1080p.mkv", 2 * GB), ("Movie.2010.1080p-poster.jpg", 1000),
                      ("Movie.2010.1080p.nfo", 900), (".DS_Store", 6148), ("readme.txt", 10),
                      ("Other Movie (2001)/Other Movie (2001).mkv", GB)])
        r = run(fs)
        u = by_id(r, "Movie.2010.1080p.mkv")
        self.assertEqual(u.folder_relpath, "")
        self.assertIsNone(u.container_relpath)
        self.assertTrue(u.shared_folder)
        self.assertIsNone(u.parsed_folder)
        self.assertEqual(u.parsed_file.title, "Movie")
        self.assertEqual(u.parsed_file.year, 2010)
        self.assertEqual([a.art_type for a in u.artwork], ["poster"])
        self.assertEqual(rels(u.nfos), ["Movie.2010.1080p.nfo"])
        # the listing has no nfo contents: unreadable, noted on the nfo, scan goes on
        self.assertIsNotNone(u.nfo)
        self.assertIn("could not read", u.nfo.error)
        self.assertEqual(r.errors, [])
        self.assertEqual(rels(r.loose_files), [".DS_Store", "readme.txt"])
        self.assertIsNone(by_id(r, "Other Movie (2001)/Other Movie (2001).mkv").container_relpath)

    def test_multi_part_is_one_unit(self):
        d = "Old Movie (1999)"
        fs = make_fs([(f"{d}/{d} cd2.avi", 700 * MB), (f"{d}/{d} cd1.avi", 700 * MB),
                      (f"{d}/{d}.nfo", 20_000), (f"{d}/{d}-poster.jpg", 1000)],
                     contents={f"{d}/{d}.nfo": fixture_nfo("Alien_(1979)_1080p.nfo")})
        r = run(fs)
        self.assertEqual(unit_ids(r), [f"{d}/{d} cd1.avi"])
        u = r.units[0]
        self.assertEqual(rels(u.videos), [f"{d}/{d} cd1.avi", f"{d}/{d} cd2.avi"])
        self.assertFalse(u.shared_folder)
        self.assertEqual(u.video_bytes, 1400 * MB)
        self.assertEqual(u.nfo.imdb_id, "tt0078748")
        self.assertEqual([a.art_type for a in u.artwork], ["poster"])

    def test_multi_part_inside_name_and_shared(self):
        d = "Two Films"
        fs = make_fs([(f"{d}/Film.A.2001.CD1.XviD-GRP.avi", 700 * MB),
                      (f"{d}/Film.A.2001.CD2.XviD-GRP.avi", 700 * MB),
                      (f"{d}/Film B (2003).mkv", GB)])
        r = run(fs)
        self.assertEqual(len(r.units), 2)
        a = by_id(r, f"{d}/Film.A.2001.CD1.XviD-GRP.avi")
        self.assertEqual(len(a.videos), 2)
        self.assertTrue(a.shared_folder)
        self.assertTrue(by_id(r, f"{d}/Film B (2003).mkv").shared_folder)

    def test_numbered_movies_with_their_own_nfos_stay_separate(self):
        d = "Mockingjay"
        fs = make_fs([(f"{d}/Mockingjay Part1.mkv", 2 * GB), (f"{d}/Mockingjay Part2.mkv", 2 * GB),
                      (f"{d}/Mockingjay Part1.nfo", 100), (f"{d}/Mockingjay Part2.nfo", 100)])
        r = run(fs)
        self.assertEqual(len(r.units), 2)
        self.assertTrue(all(u.shared_folder for u in r.units))
        self.assertEqual(sorted(rels(u.nfos)[0] for u in r.units),
                         [f"{d}/Mockingjay Part1.nfo", f"{d}/Mockingjay Part2.nfo"])

    def test_real_saga_folder_with_part_in_title_gives_two_units(self):
        d = "HARRY POTTER COMPLETE SAGA "
        rows = [(f"{d}/HARRY POTTER THE DEATHLY HALLOWS PART1 2010.mp4", 2 * GB),
                (f"{d}/HARRY POTTER THE DEATHLY HALLOWS PART2 2011.mp4", 2 * GB),
                (f"{d}/HARRY POTTER THE DEATHLY HALLOWS PART1 2010-poster.jpg", 1000),
                (f"{d}/HARRY POTTER THE DEATHLY HALLOWS PART2 2011-poster.jpg", 1000),
                (f"{d}/HARRY POTTER THE DEATHLY HALLOWS PART1 2010.nfo", 100)]
        r = run(make_fs(rows))
        self.assertEqual(len(r.units), 2)
        one, two = r.units
        self.assertTrue(one.shared_folder and two.shared_folder)
        self.assertEqual(rels(one.artwork), [rows[2][0]])
        self.assertEqual(rels(two.artwork), [rows[3][0]])
        self.assertEqual(rels(one.nfos), [rows[4][0]])
        self.assertIsNotNone(one.nfo)
        self.assertIsNone(two.nfo)   # shared folder: no "only nfo" fallback

    def test_shared_folder_two_movies(self):
        x1 = "X-Men/X-Men.2000.1080p"
        x2 = "X-Men/x.men.days.of.future.past.2014.720p"
        rows = [(f"{x1}.mkv", 2 * GB), (f"{x2}.mkv", GB),
                (f"{x1}-poster.jpg", 1000), (f"{x2}-fanart.jpg", 2000),
                (f"{x1}.nfo", 500), (f"{x2}.en.srt", 3000),
                ("X-Men/Subs/x.men.days.of.future.past.2014.720p.fr.srt", 3000),
                ("X-Men/Subs/English.srt", 3000),
                ("X-Men/poster.jpg", 999), ("X-Men/www.YTS.MX.jpg", 50), ("X-Men/.DS_Store", 6148)]
        r = run(make_fs(rows))
        self.assertEqual(unit_ids(r), [f"{x1}.mkv", f"{x2}.mkv"])
        first, second = r.units
        for u in r.units:
            self.assertTrue(u.shared_folder)
            self.assertIsNone(u.parsed_folder)
            self.assertEqual(u.folder_relpath, "X-Men")
        self.assertEqual(first.parsed_file.title, "X-Men")
        self.assertEqual(second.parsed_file.title, "X Men Days of Future Past")
        self.assertEqual(rels(first.artwork), [f"{x1}-poster.jpg"])
        self.assertEqual(rels(second.artwork), [f"{x2}-fanart.jpg"])
        self.assertEqual(rels(first.nfos), [f"{x1}.nfo"])
        self.assertIsNotNone(first.nfo)
        self.assertIsNone(second.nfo)
        self.assertEqual(sorted(s.sub_lang for s in second.subtitles), ["en", "fr"])
        # matched no video name: "other" of the closest unit (a tie -> the first one), noted
        unmatched = first.other + second.other
        self.assertEqual(sorted(rels(unmatched)), ["X-Men/Subs/English.srt", "X-Men/poster.jpg"])
        self.assertTrue(all(f.note for f in unmatched))
        # junk and system files stay junk/system so they are still cleaned up
        self.assertEqual(rels(first.junk + second.junk), ["X-Men/www.YTS.MX.jpg"])
        self.assertEqual(rels(first.system + second.system), ["X-Men/.DS_Store"])

    def test_longest_video_name_wins_and_needs_a_boundary(self):
        rows = [("Saw/Saw.mkv", GB), ("Saw/Saw 2.mkv", GB), ("Saw/Saw 2-poster.jpg", 1),
                ("Saw/Saw-poster.jpg", 1), ("Saw/Sawmill-poster.jpg", 1)]
        r = run(make_fs(rows))
        saw2, saw = by_id(r, "Saw/Saw 2.mkv"), by_id(r, "Saw/Saw.mkv")
        self.assertEqual(rels(saw2.artwork), ["Saw/Saw 2-poster.jpg"])
        self.assertEqual(rels(saw.artwork), ["Saw/Saw-poster.jpg"])
        self.assertEqual(rels(saw.other + saw2.other), ["Saw/Sawmill-poster.jpg"])

    def test_identical_video_names_share_the_nfo(self):
        d = "Fantasia (1940) 720p"
        rows = [(f"{d}/{d}.m4v", 700 * MB), (f"{d}/{d}.mp4", 730 * MB), (f"{d}/{d}.nfo", 100),
                (f"{d}/{d}-poster.jpg", 1000), (f"{d}/movieset-poster.jpg", 1000)]
        fs = make_fs(rows, contents={f"{d}/{d}.nfo": fixture_nfo("Alien_(1979)_1080p.nfo")})
        r = run(fs)
        m4v, mp4 = by_id(r, f"{d}/{d}.m4v"), by_id(r, f"{d}/{d}.mp4")
        self.assertTrue(m4v.shared_folder and mp4.shared_folder)
        self.assertEqual(rels(m4v.nfos), [f"{d}/{d}.nfo"])      # the file has one owner
        self.assertEqual(mp4.nfos, [])
        self.assertEqual(m4v.nfo.imdb_id, "tt0078748")          # both get the parsed nfo
        self.assertEqual(mp4.nfo.imdb_id, "tt0078748")
        self.assertIsNot(m4v.nfo, mp4.nfo)
        self.assertEqual(sorted(a.art_type for a in m4v.artwork), ["movieset-poster", "poster"])

    def test_nested_movie_folder(self):
        outer = "The Good Dinosaur (2015) 1080p"
        inner = f"{outer}/The Great Debaters (2007) 720p"
        rows = [(f"{outer}/{outer}.mp4", GB), (f"{outer}/{outer}.nfo", 100),
                (f"{outer}/poster.jpg", 100), (f"{inner}/The Great Debaters (2007) 720p.mp4", GB),
                (f"{inner}/The Great Debaters (2007) 720p.nfo", 100)]
        r = run(make_fs(rows))
        self.assertEqual(len(r.units), 2)
        o = by_id(r, f"{outer}/{outer}.mp4")
        i = by_id(r, f"{inner}/The Great Debaters (2007) 720p.mp4")
        self.assertFalse(o.shared_folder)
        self.assertEqual(rels(o.nfos), [f"{outer}/{outer}.nfo"])
        self.assertEqual(rels(i.nfos), [f"{inner}/The Great Debaters (2007) 720p.nfo"])
        self.assertEqual(i.container_relpath, outer)
        self.assertEqual(i.folder_relpath, inner)
        self.assertIn("another movie folder", o.videos[0].note)
        self.assertIn("inside the folder of another movie", i.videos[0].note)
        self.assertEqual(o.parsed_folder.title, "The Good Dinosaur")


class PartialSkippedEmptyTests(unittest.TestCase):
    def test_folder_with_only_partial_files(self):
        rows = [("Some Movie (2020)/Some.Movie.2020.mkv.part", 3 * GB),
                ("Some Movie (2020)/www.YTS.MX.jpg", 50)]
        r = run(make_fs(rows))
        self.assertEqual(r.units, [])
        self.assertEqual(rels(r.partial_downloads), ["Some Movie (2020)/Some.Movie.2020.mkv.part"])
        self.assertEqual(r.partial_downloads[0].kind, Kind.PARTIAL)
        self.assertEqual(rels(r.loose_files), ["Some Movie (2020)/www.YTS.MX.jpg"])

    def test_partial_inside_a_movie_folder(self):
        rows = [("M (2001)/M (2001).mkv", 2 * GB), ("M (2001)/M (2001).sample.mkv.part", 10 * MB)]
        r = run(make_fs(rows))
        self.assertEqual(unit_ids(r), ["M (2001)/M (2001).mkv"])
        self.assertEqual(rels(r.partial_downloads), ["M (2001)/M (2001).sample.mkv.part"])
        u = r.units[0]
        self.assertEqual(u.samples + u.other + u.junk, [])

    def test_skipped_folders(self):
        rows = [(".deletedByTMM/Old (2000)/Old.mkv", 5 * GB),
                (".deletedByTMM/x-fanart.jpg", 1000),
                ("Pending Files/A (2025)/A.mp4.part", 3 * GB),
                ("Pending Files/B.mkv", GB),
                ("Pending Files/Empty Inside/", -1),
                ("_Plex Fixer Holding/C.mkv", 7),
                ("Real (2001)/Real (2001).mkv", 2 * GB),
                ("Real (2001)/.actors/Some_Actor.jpg", 20),
                ("Real (2001)/Plex Versions/Custom_ Universal TV 57/Real (2001).mp4", 800 * MB),
                ("Real (2001)/Plex Versions/Custom_ Universal TV 57/Real (2001).11592.srt", 100)]
        r = run(make_fs(rows))
        got = [(s.relpath, s.reason, s.size_bytes, s.file_count) for s in r.skipped_dirs]
        self.assertEqual(got, [
            (".deletedByTMM", "tinyMediaManager trash", 5 * GB + 1000, 2),
            ("Pending Files", "download folder", 4 * GB, 2),
            ("Real (2001)/.actors", "hidden folder", 20, 1),
            ("Real (2001)/Plex Versions", "Plex optimized versions (managed by Plex)",
             800 * MB + 100, 2),
            ("_Plex Fixer Holding", "Plex Fixer holding folder", 7, 1),
        ])
        self.assertEqual(unit_ids(r), ["Real (2001)/Real (2001).mkv"])
        self.assertEqual(r.partial_downloads, [])      # Pending Files is never looked into
        self.assertEqual(r.loose_files, [])
        self.assertEqual(r.empty_dirs, [])
        self.assertEqual(r.total_files, 9)
        self.assertEqual(r.total_bytes, sum(max(s, 0) for _p, s in rows))
        self.assertEqual(r.units[0].other, [])

    def test_skip_reason_words(self):
        s = Settings()
        self.assertEqual(scan.skip_reason("@eaDir", s), "Synology thumbnail folder")
        self.assertEqual(scan.skip_reason("$RECYCLE.BIN", s), "recycle bin")
        self.assertEqual(scan.skip_reason("Incomplete Downloads", s), "download folder")
        self.assertEqual(scan.skip_reason("lost+found", s), "system folder")

    def test_bad_skip_rule_is_reported_not_fatal(self):
        r = run(make_fs([("A (2000)/A (2000).mkv", GB)]), skip_dir_patterns=["(unclosed"])
        self.assertEqual(len(r.units), 1)
        self.assertEqual(len(r.errors), 1)
        self.assertIn("not a valid pattern", r.errors[0])

    def test_empty_dirs_topmost_only(self):
        rows = [("Empty Movie (2000)/", -1),
                ("Android/", -1), ("Android/data/", -1), ("Android/data/cache/art/", -1),
                ("Movie (2001)/Movie (2001).mkv", GB), ("Movie (2001)/Images/", -1),
                ("Only Hidden/.thumbs/a.jpg", 5)]
        r = run(make_fs(rows))
        self.assertEqual(r.empty_dirs, ["Android", "Empty Movie (2000)", "Movie (2001)/Images"])
        self.assertEqual(unit_ids(r), ["Movie (2001)/Movie (2001).mkv"])


class DiscTests(unittest.TestCase):
    def test_video_ts_folder(self):
        d = "Some Film (1999)"
        rows = [(f"{d}/VIDEO_TS/VIDEO_TS.IFO", 20_000), (f"{d}/VIDEO_TS/VIDEO_TS.VOB", MB),
                (f"{d}/VIDEO_TS/VTS_01_1.VOB", GB), (f"{d}/VIDEO_TS/VTS_01_2.VOB", 500 * MB),
                (f"{d}/AUDIO_TS/", -1), (f"{d}/folder.jpg", 1000)]
        r = run(make_fs(rows))
        self.assertEqual(unit_ids(r), [f"{d}/VIDEO_TS/VTS_01_1.VOB"])
        u = r.units[0]
        self.assertTrue(u.disc_structure)
        self.assertEqual(u.folder_relpath, d)
        self.assertEqual(rels(u.videos), [f"{d}/VIDEO_TS/VTS_01_1.VOB", f"{d}/VIDEO_TS/VTS_01_2.VOB",
                                          f"{d}/VIDEO_TS/VIDEO_TS.VOB"])
        self.assertEqual(rels(u.other), [f"{d}/VIDEO_TS/VIDEO_TS.IFO"])
        self.assertEqual([a.art_type for a in u.artwork], ["poster"])
        self.assertEqual(u.parsed_folder.title, "Some Film")
        self.assertEqual(r.empty_dirs, [f"{d}/AUDIO_TS"])

    def test_bdmv_and_iso(self):
        rows = [("Blu (2010)/BDMV/STREAM/00002.m2ts", 100 * MB),
                ("Blu (2010)/BDMV/STREAM/00001.m2ts", 20 * GB),
                ("Blu (2010)/BDMV/index.bdmv", 300), ("Blu (2010)/CERTIFICATE/id.bdmv", 100),
                ("Iso Movie (2005)/Iso Movie (2005).iso", 7 * GB),
                ("Iso Movie (2005)/Iso Movie (2005).nfo", 100)]
        r = run(make_fs(rows))
        self.assertEqual(unit_ids(r), ["Blu (2010)/BDMV/STREAM/00001.m2ts",
                                       "Iso Movie (2005)/Iso Movie (2005).iso"])
        blu, iso = r.units
        self.assertTrue(blu.disc_structure and iso.disc_structure)
        self.assertEqual(len(blu.videos), 2)
        self.assertEqual(rels(blu.other), ["Blu (2010)/BDMV/index.bdmv",
                                           "Blu (2010)/CERTIFICATE/id.bdmv"])
        self.assertEqual(rels(iso.nfos), ["Iso Movie (2005)/Iso Movie (2005).nfo"])
        self.assertIsNotNone(iso.nfo)


class CompanionFileTests(unittest.TestCase):
    def test_extras_folder_and_suffix(self):
        d = "Mad Max - Fury Road (2015)"
        rows = [(f"{d}/{d}.mkv", 20 * GB), (f"{d}/Featurettes/Making Of.mkv", 200 * MB),
                (f"{d}/Behind The Scenes/On set.mp4", 100 * MB),
                (f"{d}/{d}-trailer.mp4", 100 * MB), (f"{d}/Extras/Crash and Smash.mkv", 50 * MB)]
        r = run(make_fs(rows))
        self.assertEqual(unit_ids(r), [f"{d}/{d}.mkv"])
        extras = {e.relpath: e.extra_type for e in r.units[0].extras}
        self.assertEqual(extras, {f"{d}/Featurettes/Making Of.mkv": "featurette",
                                  f"{d}/Behind The Scenes/On set.mp4": "behindthescenes",
                                  f"{d}/{d}-trailer.mp4": "trailer",
                                  f"{d}/Extras/Crash and Smash.mkv": "other"})
        self.assertTrue(all(e.kind == Kind.EXTRA for e in r.units[0].extras))

    def test_sample_subfolder_and_sample_only_folder(self):
        rows = [("Obsession 2026/Obsession 2026.mkv", 5 * GB),
                ("Obsession 2026/Sample/Obsession.2026.1080p.sample.mkv", 115 * MB),
                ("Obsession 2026/Sample/clip.mkv", 30 * MB),
                ("Crimson Peak/SaMple.avi", 8 * MB), ("Crimson Peak/.DS_Store", 6148)]
        r = run(make_fs(rows))
        self.assertEqual(unit_ids(r), ["Obsession 2026/Obsession 2026.mkv"])
        self.assertEqual(rels(r.units[0].samples), ["Obsession 2026/Sample/Obsession.2026.1080p.sample.mkv",
                                                    "Obsession 2026/Sample/clip.mkv"])
        loose = {f.relpath: f.kind for f in r.loose_files}
        self.assertEqual(loose, {"Crimson Peak/SaMple.avi": Kind.SAMPLE,
                                 "Crimson Peak/.DS_Store": Kind.SYSTEM})

    def test_subs_folder(self):
        d = "Alison (2016) [1080p] [WEBRip] [YTS.MX]"
        rows = [(f"{d}/Alison.2016.1080p.WEBRip.x264-[YTS.MX].mp4", GB),
                (f"{d}/Subs/SDH.fre.HI.srt", 70_000), (f"{d}/Subs/English.srt", 70_000)]
        r = run(make_fs(rows))
        u = r.units[0]
        self.assertEqual({s.relpath: (s.sub_lang, s.sub_flags) for s in u.subtitles},
                         {f"{d}/Subs/SDH.fre.HI.srt": ("fr", ["sdh"]),
                          f"{d}/Subs/English.srt": ("en", [])})

    def test_other_subfolders_belong_to_the_movie(self):
        d = "Anger.Management.2003.1080p.BluRay.x264.AC3-ETRG"
        rows = [(f"{d}/{d}.mkv", 2 * GB), (f"{d}/Screenshots/shot (1).png", 300_000),
                (f"{d}/Screenshots/fanart.jpg", 300_000), (f"{d}/Info/notes.nfo", 100),
                (f"{d}/Cover+$creens/Thumbs.db", 1000)]
        r = run(make_fs(rows))
        u = r.units[0]
        self.assertEqual(u.artwork, [])
        self.assertEqual(sorted(rels(u.other)), [f"{d}/Info/notes.nfo",
                                                 f"{d}/Screenshots/fanart.jpg",
                                                 f"{d}/Screenshots/shot (1).png"])
        self.assertTrue(all(f.art_type is None for f in u.other))
        self.assertEqual(rels(u.system), [f"{d}/Cover+$creens/Thumbs.db"])
        self.assertIsNone(u.nfo)     # the only direct nfo is missing; Info/notes.nfo is not used

    def test_junk_and_system_files(self):
        d = "Movie (2000)"
        rows = [(f"{d}/{d}.mp4", GB), (f"{d}/www.YTS.MX.jpg", 50_000),
                (f"{d}/YTSProxies.com.txt", 100), (f"{d}/.DS_Store", 6148),
                (f"{d}/Thumbs.db", 1000), (f"{d}/._{d}.mp4", 4096), (f"{d}/notes.txt", 10)]
        r = run(make_fs(rows))
        u = r.units[0]
        self.assertEqual(sorted(rels(u.junk)), [f"{d}/YTSProxies.com.txt", f"{d}/www.YTS.MX.jpg"])
        self.assertEqual(sorted(rels(u.system)), [f"{d}/.DS_Store", f"{d}/._{d}.mp4", f"{d}/Thumbs.db"])
        self.assertEqual(rels(u.other), [f"{d}/notes.txt"])
        self.assertEqual(len(u.videos), 1)

    def test_nfo_chosen_by_video_name(self):
        d = "Alien DC (1979) [1080p]"
        video = "Alien_(1979)_1080p"
        rows = [(f"{d}/{video}.mkv", 2 * GB), (f"{d}/{video}.nfo", 13_480),
                (f"{d}/release.nfo", 10_903)]
        contents = {f"{d}/{video}.nfo": fixture_nfo("Alien_(1979)_1080p.nfo"),
                    f"{d}/release.nfo": fixture_nfo(
                        "12.Angry.Men.1957.2160p.4K.BluRay.x265.10bit.AAC5.1-_YTS.MX_.nfo")}
        r = run(make_fs(rows, contents))
        u = r.units[0]
        self.assertEqual(u.nfo.relpath, f"{d}/{video}.nfo")
        self.assertEqual(u.nfo.imdb_id, "tt0078748")
        self.assertEqual(len(u.nfos), 2)
        self.assertEqual(u.parsed_folder.edition, "Director's Cut")

    def test_nfo_fallbacks_only_nfo_then_movie_nfo(self):
        rows = [("A (2000)/A.2000.mkv", GB), ("A (2000)/whatever.nfo", 10),
                ("B (2001)/B.2001.mkv", GB), ("B (2001)/x.nfo", 10), ("B (2001)/movie.nfo", 10),
                ("C (2002)/C.2002.mkv", GB), ("C (2002)/x.nfo", 10), ("C (2002)/y.nfo", 10)]
        contents = {"A (2000)/whatever.nfo": fixture_nfo("Alien_(1979)_1080p.nfo"),
                    "B (2001)/movie.nfo": fixture_nfo("Kung_Fu_Panda_3_(2016)_720p.nfo")}
        r = run(make_fs(rows, contents))
        self.assertEqual(by_id(r, "A (2000)/A.2000.mkv").nfo.imdb_id, "tt0078748")
        self.assertEqual(by_id(r, "B (2001)/B.2001.mkv").nfo.relpath, "B (2001)/movie.nfo")
        self.assertIsNone(by_id(r, "C (2002)/C.2002.mkv").nfo)


class _BrokenFS(ListingFS):
    """A ListingFS whose listdir fails for some folders."""

    broken = ("Broken (2000)",)

    def listdir(self, relpath=""):
        if relpath in self.broken:
            raise PermissionError(13, "Permission denied", relpath)
        return super().listdir(relpath)


class _BrokenRootFS(ListingFS):
    def listdir(self, relpath=""):
        raise OSError(5, "Input/output error")


class ErrorAndBehaviourTests(unittest.TestCase):
    def test_unreadable_folder_is_reported_and_scan_continues(self):
        rows = [("Broken (2000)/Broken (2000).mkv", GB), ("Fine (2001)/Fine (2001).mkv", GB)]
        fs = _BrokenFS([(rel, size, MTIME) for rel, size in rows])
        r = scan_library(fs, Settings())
        self.assertEqual(unit_ids(r), ["Fine (2001)/Fine (2001).mkv"])
        self.assertEqual(len(r.errors), 1)
        self.assertIn("Broken (2000)", r.errors[0])
        self.assertIn("permission denied", r.errors[0])
        self.assertNotIn("Broken (2000)", r.empty_dirs)   # unknown is not empty

    def test_unreadable_root(self):
        fs = _BrokenRootFS([("A/a.mkv", 1, MTIME)])
        r = scan_library(fs, Settings())
        self.assertEqual(r.units, [])
        self.assertEqual(len(r.errors), 1)
        self.assertIn("library folder", r.errors[0])

    def test_progress_and_determinism(self):
        rows = [(f"Movie {i} ({2000 + i})/Movie {i} ({2000 + i}).mkv", GB) for i in range(12)]
        rows += [("X-Men/X-Men.2000.mkv", GB), ("X-Men/X2.2003.mkv", GB), ("Loose.2010.mkv", GB)]
        messages = []
        first = scan_library(make_fs(rows), Settings(workers=8), progress=messages.append)
        self.assertTrue(any(m.startswith("Reading folder") for m in messages))
        self.assertTrue(messages[-1].startswith("Scan finished"))
        again = scan_library(make_fs(rows), Settings(workers=8))
        single = scan_library(make_fs(rows), Settings(workers=1))
        self.assertEqual(to_jsonable(first), to_jsonable(again))
        self.assertEqual(to_jsonable(first), to_jsonable(single))
        self.assertEqual(unit_ids(first), sorted(unit_ids(first)))

    def test_settings_none_uses_defaults(self):
        r = scan_library(make_fs([("A (2000)/A (2000).mkv", GB)]), None)
        self.assertEqual(len(r.units), 1)

    def test_ctrl_c_stops_reading_threads(self):
        rows = [(f"Movie {i} ({1950 + i})/Movie {i} ({1950 + i}).mkv", GB) for i in range(40)]

        def interrupt(message):
            if message.startswith("Reading folder"):
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            scan_library(make_fs(rows), Settings(workers=8), progress=interrupt)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and any(
                t.name.startswith("plexfixer-scan") for t in threading.enumerate()):
            time.sleep(0.05)
        self.assertFalse([t.name for t in threading.enumerate()
                          if t.name.startswith("plexfixer-scan")])

    def test_loose_iso_in_root_is_a_disc_unit(self):
        r = run(make_fs([("Old Disc.iso", 4 * GB)]))
        self.assertEqual(unit_ids(r), ["Old Disc.iso"])
        self.assertTrue(r.units[0].disc_structure)
        self.assertEqual(r.units[0].folder_relpath, "")

    def test_very_deep_folders_are_reported_not_fatal(self):
        deep = "/".join(f"d{i}" for i in range(scan.MAX_DEPTH + 6))
        r = run(make_fs([(f"{deep}/x (2000).mkv", GB), ("Fine (2001)/Fine (2001).mkv", GB)]))
        self.assertEqual(unit_ids(r), ["Fine (2001)/Fine (2001).mkv"])
        self.assertTrue(any("nested too deeply" in e for e in r.errors))
        self.assertEqual(r.empty_dirs, [])


def _snapshot(root):
    """Every folder and every file (size, mtime_ns, sha1) under root."""
    dirs, files = [], {}
    for current, subdirs, filenames in os.walk(root):
        rel = os.path.relpath(current, root)
        dirs.append(rel)
        for name in filenames:
            path = os.path.join(current, name)
            st = os.lstat(path)
            with open(path, "rb") as fh:
                digest = hashlib.sha1(fh.read()).hexdigest()
            files[os.path.join(rel, name)] = (st.st_size, st.st_mtime_ns, digest)
    return sorted(dirs), files


class RealFSSafetyTests(unittest.TestCase):
    def test_scan_changes_nothing(self):
        layout = {
            "Movie (2000)/Movie (2000).mkv": b"video" * 100,
            "Movie (2000)/Movie (2000).nfo": fixture_nfo("Alien_(1979)_1080p.nfo"),
            "Movie (2000)/Movie (2000)-poster.jpg": b"jpg",
            "Movie (2000)/Subs/English.srt": b"1\n00:00:01,000 --> 00:00:02,000\nhi\n",
            "Movie (2000)/www.YTS.MX.jpg": b"ad",
            "Coll /Inner (2001)/Inner (2001).mp4": b"inner",
            ".deletedByTMM/Old.mkv": b"old",
            "Pending Files/New.mp4.part": b"part",
            "Loose.2010.mkv": b"loose",
            ".DS_Store": b"ds",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for rel, data in layout.items():
                path = os.path.join(tmp, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as fh:
                    fh.write(data)
            os.makedirs(os.path.join(tmp, "Empty"))
            try:
                os.symlink(os.path.join(tmp, "Movie (2000)"), os.path.join(tmp, "Linked Folder"))
                has_link = True
            except (OSError, NotImplementedError, AttributeError):
                has_link = False   # e.g. Windows without symlink rights
            before = _snapshot(tmp)
            result = scan_library(RealFS(tmp), Settings())
            after = _snapshot(tmp)
            self.assertEqual(before, after)
            self.assertEqual(result.root, os.path.abspath(tmp))
            self.assertEqual(unit_ids(result), ["Coll /Inner (2001)/Inner (2001).mp4",
                                                "Loose.2010.mkv", "Movie (2000)/Movie (2000).mkv"])
            movie = by_id(result, "Movie (2000)/Movie (2000).mkv")
            self.assertEqual(movie.nfo.imdb_id, "tt0078748")      # read through RealFS
            self.assertEqual(movie.videos[0].size, 500)
            self.assertEqual(by_id(result, "Coll /Inner (2001)/Inner (2001).mp4").container_relpath,
                             "Coll ")
            self.assertEqual(result.empty_dirs, ["Empty"])
            self.assertEqual(sorted(s.relpath for s in result.skipped_dirs),
                             [".deletedByTMM", "Pending Files"])
            self.assertEqual(result.total_files, len(layout) + (1 if has_link else 0))
            if has_link:   # a link is never followed: it shows up as a loose entry with a note
                link = [f for f in result.loose_files if f.relpath == "Linked Folder"]
                self.assertEqual(len(link), 1)
                self.assertIn("symbolic link", link[0].note)
                self.assertTrue(os.path.islink(os.path.join(tmp, "Linked Folder")))

    def test_source_has_no_writing_calls(self):
        with open(SCAN_SOURCE, encoding="utf-8") as fh:
            source = fh.read()
        for forbidden in ("os.remove", "os.unlink", "os.rename", "os.replace", "shutil",
                          "rmdir", "mkdir", "makedirs", "write_text", "write_bytes", "touch("):
            self.assertNotIn(forbidden, source, forbidden)
        self.assertIsNone(re.search(r"open\([^)]*['\"][^'\"]*[wax+][^'\"]*['\"]", source))
        self.assertNotIn("open(", source)   # scan reads only through the FSView
        self.assertNotIn("multiprocessing", source)


class RealListingTests(unittest.TestCase):
    def test_real_listing(self):
        if not os.path.exists(REAL_LISTING):
            self.skipTest("private real listing not present")
        fs = ListingFS.from_tsv(REAL_LISTING)
        start = time.monotonic()
        r = scan_library(fs, Settings())
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 30.0)
        ids = unit_ids(r)
        self.assertTrue(1700 <= len(ids) <= 2100, len(ids))
        self.assertEqual(len(ids), len(set(ids)))
        hp = [u for u in r.units if u.folder_relpath.startswith("Harry Potter /")]
        self.assertEqual(len(hp), 8)
        self.assertTrue(all(u.container_relpath == "Harry Potter " for u in hp))
        skipped = {s.relpath for s in r.skipped_dirs}
        self.assertIn("Pending Files", skipped)
        self.assertIn(".deletedByTMM", skipped)
        folders = {u.folder_relpath for u in r.units}
        self.assertIn("Kung Fu Panda 3 (2016) 1080p", folders)
        self.assertIn("Kung Fu Panda 3 (2016) 720p", folders)
        video_paths = {v.relpath for u in r.units for v in u.videos}
        self.assertNotIn("Crimson Peak/SaMple.avi", video_paths)
        crimson = [f for f in r.loose_files if f.relpath == "Crimson Peak/SaMple.avi"]
        self.assertEqual([f.kind for f in crimson], [Kind.SAMPLE])
        self.assertTrue(all(f.kind == Kind.PARTIAL for f in r.partial_downloads))
        self.assertFalse(any(p.relpath.startswith(("Pending Files/", ".deletedByTMM/"))
                             for p in r.partial_downloads + r.loose_files))
        # ListingFS has no nfo contents: every chosen nfo is "unreadable", nothing fails
        self.assertTrue(all(u.nfo.error for u in r.units if u.nfo is not None))
        self._print_stats(r, elapsed)

    @staticmethod
    def _print_stats(r, elapsed):
        shared = sorted({u.folder_relpath for u in r.units if u.shared_folder})
        print(f"\n[real listing] scanned in {elapsed:.2f} s")
        print(f"  units: {len(r.units)}   files: {r.total_files}   bytes: {r.total_bytes:,}")
        print(f"  shared folders ({len(shared)}): {shared[:30]}")
        print(f"  multi-part units: {[u.id for u in r.units if len(u.videos) > 1]}")
        print(f"  disc units: {[u.id for u in r.units if u.disc_structure]}")
        print(f"  nested / in a container: "
              f"{sorted({(u.container_relpath, u.folder_relpath) for u in r.units if u.container_relpath})[:12]}")
        print(f"  loose files: {len(r.loose_files)}")
        print(f"  empty dirs ({len(r.empty_dirs)}): {r.empty_dirs}")
        print(f"  partial downloads: {[p.relpath for p in r.partial_downloads]}")
        for s in r.skipped_dirs:
            print(f"  skipped: {s.relpath!r} ({s.reason}) {s.size_bytes / GB:.1f} GB in {s.file_count} files")
        print(f"  units with no .nfo file: {sum(1 for u in r.units if not u.nfos)}")
        print(f"  units whose nfo could not be read (expected for a listing): "
              f"{sum(1 for u in r.units if u.nfo is not None and u.nfo.error)}")
        print(f"  errors: {len(r.errors)}")


if __name__ == "__main__":
    unittest.main()
