"""Tests for plexfixer.identify (unittest only).

Run: python3 -m unittest tests/test_identify.py -v
Units are built by hand (scan.py is not used); folder and file names go
through names.parse_name so they look like what the scanner produces.
"""
import os
import unittest

from plexfixer import identify, names, nfo as nfo_mod
from plexfixer.identify import (
    NOTE_NFO_DIFFERENT,
    NOTE_RUNTIME,
    clean_collection_name,
    collection_from_container,
    identify_unit,
    identify_units,
    name_key,
    needs_lookup,
)
from plexfixer.models import FileEntry, Kind, MovieUnit, NfoInfo, ProbeInfo
from plexfixer.probe import compute_tier

HERE = os.path.dirname(os.path.abspath(__file__))
NFO_DIR = os.path.join(HERE, "fixtures", "nfo")
GB = 1024 ** 3


# ---------------------------------------------------------------------------
# Factory helpers
# ---------------------------------------------------------------------------

def make_nfo(imdb=None, tmdb=None, title=None, year=None, set_name=None, edition=None,
             runtime=None, original_title=None, set_id=None):
    return NfoInfo(relpath="x.nfo", title=title, original_title=original_title, year=year,
                   imdb_id=imdb, tmdb_id=tmdb, runtime_min=runtime, set_name=set_name,
                   set_tmdb_id=set_id, edition=edition)


def make_probe(width=1920, height=1080, minutes=100.0, mbps=8.0, ok=True, error=None):
    if not ok:
        return ProbeInfo(ok=False, error=error or "Invalid data found when processing input")
    tier, label = compute_tier(width, height)
    return ProbeInfo(ok=True, width=width, height=height, duration_s=minutes * 60.0,
                     video_codec="h264", bit_rate=int(mbps * 1_000_000) if mbps else None,
                     tier=tier, tier_label=label)


def make_unit(folder, video=None, size=2 * GB, nfo=None, probe=None, container=None,
              shared=False, parts=1):
    """A MovieUnit for <container>/<folder>/<video>; folder "" = a loose file in the root."""
    folder_rel = "/".join(p for p in (container, folder) if p)
    video = video or ((folder or "movie") + ".mkv")
    videos = []
    for i in range(parts):
        name = video if parts == 1 else video.replace(".mkv", " cd{}.mkv".format(i + 1))
        rel = folder_rel + "/" + name if folder_rel else name
        videos.append(FileEntry(relpath=rel, name=name, size=size, mtime=0.0, kind=Kind.VIDEO))
    return MovieUnit(
        id=videos[0].relpath, folder_relpath=folder_rel, container_relpath=container,
        videos=videos, shared_folder=shared,
        parsed_folder=names.parse_name(folder) if folder else None,
        parsed_file=names.parse_name(videos[0].name, is_file=True), nfo=nfo, probe=probe)


def fixture_nfo(filename):
    path = os.path.join(NFO_DIR, filename)
    with open(path, "rb") as fh:
        return nfo_mod.parse_nfo(fh.read(), filename)


class StubLookup:
    """Stands in for online.Lookup: answers from a dict keyed by parsed title."""

    def __init__(self, answers=None, fail=False):
        self.answers = answers or {}
        self.fail = fail
        self.calls = []

    def identify(self, parsed, duration_s=None):
        self.calls.append((parsed.title, duration_s))
        if self.fail:
            raise RuntimeError("network down")
        return self.answers.get(parsed.title)


# ---------------------------------------------------------------------------
# Collection names
# ---------------------------------------------------------------------------

class CollectionNameTests(unittest.TestCase):
    def test_clean_collection_name(self):
        cases = {
            "Kung Fu Panda Collection": "Kung Fu Panda",
            "Harry Potter ": "Harry Potter",
            "X-Men Collection": "X-Men",
            "Alien - The Complete Collection": "Alien",
            "Top Gun (Collection)": "Top Gun",
            "The Twilight Saga": "The Twilight Saga",
            "Twilight - Saga": "Twilight",
            "  Star   Wars  Collection ": "Star Wars",
            "Collection": "Collection",
            "Recollection": "Recollection",
            "": "",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(clean_collection_name(raw), expected)
                self.assertEqual(clean_collection_name(clean_collection_name(raw)), expected)

    def test_collection_from_container(self):
        cases = {
            "Harry Potter ": "Harry Potter",
            "X-Men": "X-Men",
            "Scary Movie [Quadrilogy]": "Scary Movie",
            "Scary Movie Collection 1-5": "Scary Movie",
            "Lion King the Trilogy 1-3": "Lion King",
            "The Lion King Trilogy 1994-2004": "The Lion King",
            "HARRY POTTER COMPLETE SAGA ": "Harry Potter",
            "Transformers Collection 1080p BluRay": "Transformers",
            # a collection's own TMDB id tag is neither part of the name nor a year
            "Batman Collection {tmdb-263}": "Batman",
            "Batman Collection [tmdbid-1999]": "Batman",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(collection_from_container(raw), expected)

    def test_container_that_is_a_movie_folder_is_not_a_collection(self):
        for raw in ("21 & Over (2013) 720p", "Plex Versions", "Mad Max - Fury Road (2015) 2160p",
                    "Subs", ""):
            with self.subTest(raw=raw):
                self.assertIsNone(collection_from_container(raw))

    def test_nfo_set_is_cleaned(self):
        unit = make_unit("Kung Fu Panda 3 (2016) 1080p",
                         nfo=make_nfo(imdb="tt2267968", title="Kung Fu Panda 3", year=2016,
                                      set_name="Kung Fu Panda Collection", set_id=77816))
        ident = identify_unit(unit)
        self.assertEqual(ident.collection, "Kung Fu Panda")
        self.assertEqual(ident.collection_id, 77816)

    def test_container_gives_collection_without_nfo_set(self):
        unit = make_unit("Harry Potter And The Goblet Of Fire (2005) [2160p] [4K] [BluRay] [5.1] "
                         "[YTS.MX]", container="Harry Potter ",
                         nfo=make_nfo(imdb="tt0330373", title="Harry Potter and the Goblet of "
                                      "Fire", year=2005))
        self.assertEqual(identify_unit(unit).collection, "Harry Potter")
        name_only = make_unit("X.Men.Apocalypse.2016.1080p.HDTC.AAC.x264-ETRG", container="X-Men")
        self.assertEqual(identify_unit(name_only).collection, "X-Men")

    def test_nfo_set_wins_over_container(self):
        unit = make_unit("Alien (1979)", container="Sci-Fi",
                         nfo=make_nfo(imdb="tt0078748", title="Alien", year=1979,
                                      set_name="Alien Collection"))
        self.assertEqual(identify_unit(unit).collection, "Alien")

    def test_plex_versions_subfolder_gives_no_collection(self):
        unit = make_unit("Custom_ Universal TV 57", video="21 & Over (2013).mp4",
                         container="21 & Over (2013) 720p/Plex Versions")
        self.assertIsNone(identify_unit(unit).collection)

    def test_box_set_folder_gives_collection(self):
        unit = make_unit("HARRY POTTER COMPLETE SAGA ",
                         video="HARRY POTTER THE DEATHLY HALLOWS PART1 2010.mp4", shared=True)
        self.assertEqual(identify_unit(unit).collection, "Harry Potter")
        dup = make_unit("Fantasia (1940) 720p", video="Fantasia (1940) 720p.mp4", shared=True)
        self.assertIsNone(identify_unit(dup).collection)


# ---------------------------------------------------------------------------
# Keys, titles, editions
# ---------------------------------------------------------------------------

class KeyTests(unittest.TestCase):
    def test_imdb_preferred_over_tmdb(self):
        unit = make_unit("Top Gun (1986) 1080p",
                         nfo=make_nfo(imdb="tt0092099", tmdb=744, title="Top Gun", year=1986))
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "imdb:tt0092099")
        self.assertEqual((ident.source, ident.confidence), ("nfo", "high"))
        self.assertEqual((ident.imdb_id, ident.tmdb_id), ("tt0092099", 744))

    def test_tmdb_only(self):
        unit = make_unit("Top Gun (1986) 1080p", nfo=make_nfo(tmdb=744, title="Top Gun", year=1986))
        self.assertEqual(identify_unit(unit).key, "tmdb:744")

    def test_title_and_year_from_nfo(self):
        unit = make_unit("Top Gun - Maverick - IMAX (2022) 2160p",
                         nfo=fixture_nfo("Top_Gun_-_Maverick_-_IMAX_(2022)_2160p.nfo"))
        ident = identify_unit(unit)
        self.assertEqual(ident.title, "Top Gun: Maverick")
        self.assertEqual(ident.year, 2022)
        self.assertEqual(ident.edition, "IMAX")
        self.assertEqual(ident.collection, "Top Gun")
        self.assertEqual(ident.notes, [])

    def test_nfo_without_title_uses_name(self):
        unit = make_unit("Pixels (2015) 1080p", nfo=make_nfo(imdb="tt2120120"))
        ident = identify_unit(unit)
        self.assertEqual((ident.title, ident.year), ("Pixels", 2015))

    def test_name_key_from_folder(self):
        unit = make_unit("Kung Fu Panda 3 (2016) 720p", video="kfp3.mkv")
        ident = identify_unit(unit)
        self.assertEqual(ident.key, name_key("kung fu panda 3", 2016))
        self.assertEqual(ident.key, "name:kung fu panda 3|2016")
        self.assertEqual((ident.source, ident.confidence), ("name-folder", "medium"))
        self.assertEqual(ident.title, "Kung Fu Panda 3")

    def test_name_key_falls_back_to_file_when_folder_has_no_year(self):
        unit = make_unit("Fast and Furious 7 1080p", video="Furious.7.2015.1080p.BluRay.x264.mkv")
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "name:furious 7|2015")
        self.assertEqual(ident.source, "name-file")

    def test_shared_folder_uses_file_name(self):
        unit = make_unit("HARRY POTTER COMPLETE SAGA ",
                         video="HARRY POTTER THE DEATHLY HALLOWS PART2 2011.mp4", shared=True)
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "name:harry potter the deathly hallows part 2|2011")
        self.assertEqual(ident.source, "name-file")

    def test_loose_file_in_root_uses_file_name(self):
        unit = make_unit("", video="The.Matrix.1999.720p.mkv")
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "name:the matrix|1999")
        self.assertEqual(ident.source, "name-file")

    def test_no_year_anywhere_never_merges(self):
        unit = make_unit("2018 Tomb Raider 1080p")
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "unit:" + unit.id)
        self.assertEqual(ident.confidence, "low")
        self.assertEqual(ident.title, "2018 Tomb Raider")

    def test_edition_nfo_none_falls_back_to_folder(self):
        unit = make_unit("Deadpool 2 Super Duper Cut (2018) 1080p",
                         nfo=fixture_nfo("Deadpool_2_Super_Duper_Cut_(2018)_1080p.nfo"))
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "imdb:tt5463162")
        self.assertEqual(ident.tmdb_id, 383498)
        self.assertEqual(ident.edition, "Super Duper Cut")
        self.assertEqual(ident.title, "Deadpool 2")

    def test_edition_from_file_name(self):
        unit = make_unit("Alien (1979)", video="Alien.1979.Directors.Cut.1080p.mkv")
        self.assertEqual(identify_unit(unit).edition, "Director's Cut")

    def test_nfo_edition_wins_and_is_canonical(self):
        unit = make_unit("Blade Runner (1982)",
                         nfo=make_nfo(imdb="tt0083658", title="Blade Runner", year=1982,
                                      edition="Directors Cut"))
        self.assertEqual(identify_unit(unit).edition, "Director's Cut")

    def test_identify_units_keyed_by_unit_id(self):
        units = [make_unit("B (2001)"), make_unit("A (2000)")]
        result = identify_units(units)
        self.assertEqual(list(result), sorted(u.id for u in units))

    def test_plex_id_tag_in_the_name_gives_the_key(self):
        """Plex's own example: the {imdb-...} / {tmdb-...} tag names the exact movie."""
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}",
                         video="Batman Begins (2005) {imdb-tt0372784}.mp4")
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "imdb:tt0372784")
        self.assertEqual((ident.source, ident.confidence), (identify.SOURCE_NAME_TAG, "high"))
        self.assertEqual((ident.title, ident.year), ("Batman Begins", 2005))
        self.assertEqual((ident.imdb_id, ident.tmdb_id, ident.notes), ("tt0372784", None, []))
        unit = make_unit("Batman Begins (2005) {tmdb-272}",
                         video="Batman Begins (2005) {tmdb-272}.mp4")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.tmdb_id, ident.source), ("tmdb:272", 272, "name-tag"))

    def test_nfo_id_beats_a_name_tag(self):
        unit = make_unit("Batman Begins (2005) {tmdb-272}",
                         nfo=make_nfo(imdb="tt0372784", title="Batman Begins", year=2005))
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source, ident.confidence),
                         ("imdb:tt0372784", "nfo", "high"))
        self.assertEqual((ident.tmdb_id, ident.notes), (None, []))


# ---------------------------------------------------------------------------
# Sanity checks
# ---------------------------------------------------------------------------

class SanityCheckTests(unittest.TestCase):
    def test_nfo_for_a_different_movie(self):
        unit = make_unit("Overboard (2018)", video="Overboard.2018.1080p.mkv",
                         nfo=make_nfo(imdb="tt0332280", title="The Notebook", year=2004))
        ident = identify_unit(unit)
        self.assertIn(NOTE_NFO_DIFFERENT, ident.notes)
        self.assertEqual(ident.confidence, "medium")
        self.assertEqual(ident.key, "imdb:tt0332280")

    def test_similar_title_is_fine_even_if_year_is_off(self):
        unit = make_unit("Harry Potter And The Deathly Hallows Part 1 (2011)",
                         nfo=fixture_nfo("Harry.Potter.And.The.Deathly.Hallows.Part.1.2010.2160p."
                                         "4K.BluRay.x265.10bit.HDR.AAC5.1-_YTS.MX_.nfo"))
        ident = identify_unit(unit)
        self.assertEqual(ident.notes, [])
        self.assertEqual(ident.confidence, "high")

    def test_close_year_is_fine_even_if_title_differs(self):
        unit = make_unit("Wo Hu Cang Long (2000)",
                         nfo=make_nfo(imdb="tt0190332", title="Crouching Tiger, Hidden Dragon",
                                      year=2000))
        self.assertEqual(identify_unit(unit).confidence, "high")

    def test_file_name_matching_the_nfo_is_trusted(self):
        unit = make_unit("Overboard (2018)", video="The.Notebook.2004.720p.mkv",
                         nfo=make_nfo(imdb="tt0332280", title="The Notebook", year=2004))
        self.assertEqual(identify_unit(unit).notes, [])

    def test_meaningless_file_name_does_not_hide_a_bad_folder(self):
        unit = make_unit("Overboard (2018)", video="movie.mkv",
                         nfo=make_nfo(imdb="tt0332280", title="The Notebook", year=2004))
        self.assertIn(NOTE_NFO_DIFFERENT, identify_unit(unit).notes)

    def test_runtime_check(self):
        good = make_unit("Kung Fu Panda 3 (2016) 720p",
                         nfo=fixture_nfo("Kung_Fu_Panda_3_(2016)_720p.nfo"),
                         probe=make_probe(1280, 544, minutes=95))
        self.assertEqual(identify_unit(good).notes, [])
        bad = make_unit("Kung Fu Panda 3 (2016) 720p",
                        nfo=fixture_nfo("Kung_Fu_Panda_3_(2016)_720p.nfo"),
                        probe=make_probe(1280, 544, minutes=140))
        ident = identify_unit(bad)
        self.assertEqual(ident.notes, [NOTE_RUNTIME])
        self.assertEqual(ident.confidence, "medium")

    def test_runtime_tolerance_is_ten_minutes_or_ten_percent(self):
        nfo = make_nfo(imdb="tt1", title="Long Movie", year=2000, runtime=200)
        within = make_unit("Long Movie (2000)", nfo=nfo, probe=make_probe(minutes=219))
        self.assertEqual(identify_unit(within).notes, [])
        outside = make_unit("Long Movie (2000)", nfo=nfo, probe=make_probe(minutes=221))
        self.assertEqual(identify_unit(outside).notes, [NOTE_RUNTIME])

    def test_runtime_check_skipped_for_multi_part_and_unreadable(self):
        nfo = make_nfo(imdb="tt1", title="Long Movie", year=2000, runtime=180)
        multi = make_unit("Long Movie (2000)", nfo=nfo, probe=make_probe(minutes=90), parts=2)
        self.assertEqual(identify_unit(multi).notes, [])
        broken = make_unit("Long Movie (2000)", nfo=nfo, probe=make_probe(ok=False))
        self.assertEqual(identify_unit(broken).notes, [])


# ---------------------------------------------------------------------------
# needs_lookup and online
# ---------------------------------------------------------------------------

class NeedsLookupTests(unittest.TestCase):
    def test_needs_lookup(self):
        tomb = make_unit("2018 Tomb Raider 1080p")
        named = make_unit("Pixels (2015) 1080p")
        wrong = make_unit("Overboard (2018)", nfo=make_nfo(imdb="tt0332280", title="The Notebook",
                                                           year=2004))
        good = make_unit("Kung Fu Panda 3 (2016) 1080p",
                         nfo=fixture_nfo("Kung_Fu_Panda_3_(2016)_720p.nfo"))
        units = [tomb, named, wrong, good]
        identities = identify_units(units)
        self.assertEqual(needs_lookup(units, identities), sorted([tomb.id, wrong.id]))

    def test_unit_without_identity_is_listed(self):
        unit = make_unit("Pixels (2015) 1080p")
        self.assertEqual(needs_lookup([unit], {}), [unit.id])


class OnlineTests(unittest.TestCase):
    def test_confident_online_match_is_used(self):
        unit = make_unit("2018 Tomb Raider 1080p", probe=make_probe(minutes=118))
        lookup = StubLookup({"2018 Tomb Raider": {
            "tmdb_id": 338970, "imdb_id": "tt1365519", "title": "Tomb Raider", "year": 2018,
            "collection": "Tomb Raider Collection", "collection_id": 1, "confidence": "high"}})
        ident = identify_units([unit], online=lookup)[unit.id]
        self.assertEqual(ident.key, "imdb:tt1365519")
        self.assertEqual((ident.source, ident.confidence), ("online", "medium"))
        self.assertEqual((ident.title, ident.year), ("Tomb Raider", 2018))
        self.assertEqual(ident.collection, "Tomb Raider")
        self.assertEqual(lookup.calls, [("2018 Tomb Raider", 118 * 60.0)])
        self.assertEqual(needs_lookup([unit], {unit.id: ident}), [])

    def test_unsure_online_match_only_leaves_a_note(self):
        unit = make_unit("2018 Tomb Raider 1080p")
        lookup = StubLookup({"2018 Tomb Raider": {
            "tmdb_id": 338970, "imdb_id": "tt1365519", "title": "Tomb Raider", "year": 2018,
            "confidence": "medium"}})
        ident = identify_units([unit], online=lookup)[unit.id]
        self.assertEqual(ident.key, "unit:" + unit.id)
        self.assertEqual(ident.confidence, "low")
        self.assertEqual(len(ident.notes), 1)
        self.assertIn("Tomb Raider (2018)", ident.notes[0])

    def test_units_with_nfo_ids_are_not_looked_up(self):
        unit = make_unit("Kung Fu Panda 3 (2016) 1080p",
                         nfo=fixture_nfo("Kung_Fu_Panda_3_(2016)_720p.nfo"))
        lookup = StubLookup()
        identify_units([unit], online=lookup)
        self.assertEqual(lookup.calls, [])

    def test_online_failure_does_not_break(self):
        unit = make_unit("Pixels 1080p")
        ident = identify_units([unit], online=StubLookup(fail=True))[unit.id]
        self.assertEqual(ident.notes, ["online lookup failed"])
        self.assertEqual(ident.confidence, "low")

    def test_container_collection_kept_over_online(self):
        unit = make_unit("X.Men.Apocalypse.2016.1080p.HDTC.AAC.x264-ETRG", container="X-Men")
        lookup = StubLookup({"X Men Apocalypse": {
            "tmdb_id": 246655, "imdb_id": "tt3385516", "title": "X-Men: Apocalypse",
            "year": 2016, "collection": "X-Men Collection", "confidence": "high"}})
        ident = identify_units([unit], online=lookup)[unit.id]
        self.assertEqual(ident.key, "imdb:tt3385516")
        self.assertEqual(ident.collection, "X-Men")


if __name__ == "__main__":
    unittest.main()
