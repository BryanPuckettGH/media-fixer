"""Plex naming fixes on the names side (unittest only).

Run: python3 -B -m unittest tests/test_naming_fixes_names.py -v

Two findings of the Plex naming audit (support.plex.tv "Naming and organizing
your Movie media files"):
- H2: "dvdX" is one of Plex's split names (cdX, discX, diskX, dvdX, partX, ptX),
  so "Spartacus (1960) - dvd1.mkv" + "- dvd2.mkv" are two parts of one movie.
  "DVD" on its own is also a release word (DVDRip, DVDR, DVD5, DVD9), and those
  must never become parts.
- H1: Plex's match-id tags "{imdb-tt0372784}" / "{tmdb-272}" (and the
  "[imdb-...]" / "[tmdbid-...]" forms other tools write) are read into
  ParsedName.imdb_id / tmdb_id and used by identify.py as an id source when
  there is no .nfo id. The tag text never reaches the title or the year.

The scan tests use ListingFS (no files are read); decide is only asked for its
strong group keys.
"""
import unittest

from plexfixer import decide, identify, scan
from plexfixer.fsview import ListingFS
from plexfixer.identify import (
    NOTE_NFO_DIFFERENT,
    NOTE_TAG_NOT_NFO,
    NOTE_TAGS_DIFFER,
    SOURCE_NAME_TAG,
    identify_unit,
    identify_units,
    name_tag_ids,
    needs_lookup,
)
from plexfixer.models import Settings, to_jsonable
from plexfixer.names import parse_name, split_known_ext, strip_part_marker
from tests.test_identify import StubLookup, make_nfo, make_unit

GB = 1024 ** 3
MTIME = 1_700_000_000.0


def listing(rows):
    """A ListingFS of (relpath, size) rows."""
    return ListingFS([(rel, size, MTIME) for rel, size in rows], root="/lib/Movies")


def scan_rows(rows):
    return scan.scan_library(listing(rows), Settings())


# ---------------------------------------------------------------------------
# H2: dvdX split names
# ---------------------------------------------------------------------------

class DvdSplitNameTests(unittest.TestCase):
    def test_plex_spartacus_example(self):
        """Plex's own spelling: "MovieName (year) - dvdX.ext"."""
        for number in (1, 2):
            name = "Spartacus (1960) - dvd{}.mkv".format(number)
            p = parse_name(name, is_file=True)
            self.assertEqual((p.title, p.year, p.part), ("Spartacus", 1960, number), name)
            self.assertEqual(strip_part_marker(split_known_ext(name)[0]),
                             ("Spartacus (1960)", number))

    def test_scene_style_gone_with_the_wind(self):
        for number in (1, 2):
            name = "Gone.with.the.Wind.1939.dvd{}.avi".format(number)
            p = parse_name(name, is_file=True)
            self.assertEqual((p.title, p.year, p.part), ("Gone with the Wind", 1939, number), name)
            self.assertEqual(strip_part_marker(split_known_ext(name)[0]),
                             ("Gone.with.the.Wind.1939", number))

    def test_every_position(self):
        """After the year (tail), at the end of a title without a year, and mid-name."""
        cases = {
            "Movie (2001) DVD2.mkv": ("Movie", 2001, 2),          # tail, upper case
            "Movie (2001) dvd10.mkv": ("Movie", 2001, 10),
            "Movie (2001) dvd01.mkv": ("Movie", 2001, 1),
            "Spartacus dvd2.mkv": ("Spartacus", None, 2),         # end of the title, no year
            "Spartacus - DVD1.mkv": ("Spartacus", None, 1),
            "Movie.2001.XviD.DVD1-GRP.avi": ("Movie", 2001, 1),  # mid-name, after a tag
            "Movie.2001.DVDR.dvd2.mkv": ("Movie", 2001, 2),      # DVDR is a tag, dvd2 the part
        }
        for name, expected in cases.items():
            p = parse_name(name, is_file=True)
            self.assertEqual((p.title, p.year, p.part), expected, name)

    def test_dvd_release_words_are_not_parts(self):
        names = [
            "Movie (2001) DVDRip", "Movie (2001) DVD5", "Movie (2001) DVD9", "Movie (2001) dvd5",
            "Movie (2001) DVD-5", "Movie (2001) DVD-9", "Movie (2001) DVD 5", "Movie (2001) DVD.9",
            "Movie (2001) DVD 5.1", "Movie (2001) DVD 2.0", "Movie (2001) DVD 1080p",
            "Movie (2001) DVDR", "Movie (2001) DVD-R", "Movie (2001) DVDSCR", "Movie (2001) DVD",
            "Movie (2001) DVD5 x264", "Movie.2001.PAL.DVD9.x264-GRP", "Movie 2001 NTSC DVD5",
            "Movie DVD5", "Movie (2001) HDDVD",
        ]
        for name in names:
            for is_file, text in ((False, name), (True, name + ".mkv")):
                p = parse_name(text, is_file=is_file)
                self.assertIsNone(p.part, text)
                self.assertEqual(p.title, "Movie", text)
            self.assertEqual(strip_part_marker(name), (name, None), name)

    def test_dvd_glued_to_a_channel_layout_is_not_a_part(self):
        for name in ("Movie.2001.DVD2.0.x264", "Movie (2001) DVD7.1", "Movie.2001.dvd2,0"):
            for is_file, text in ((False, name), (True, name + ".mkv")):
                self.assertIsNone(parse_name(text, is_file=is_file).part, text)
            self.assertEqual(strip_part_marker(name), (name, None), name)
        # A real part number still counts when a resolution follows it.
        self.assertEqual(parse_name("Movie.2001.dvd1.1080p.mkv", is_file=True).part, 1)
        self.assertEqual(parse_name("Movie (2001) - dvd2.mkv", is_file=True).part, 2)

    def test_dvd_glued_to_a_word_is_not_a_part(self):
        self.assertEqual(strip_part_marker("Movie HDDVD1"), ("Movie HDDVD1", None))
        self.assertIsNone(parse_name("Movie (2001) HDDVD1.mkv", is_file=True).part)

    def test_other_split_names_still_work(self):
        for word in ("cd", "disc", "disk", "part", "pt"):
            name = "Spartacus (1960) - {}2.mkv".format(word)
            self.assertEqual(parse_name(name, is_file=True).part, 2, name)
            self.assertEqual(strip_part_marker(split_known_ext(name)[0]), ("Spartacus (1960)", 2))

    def test_scan_stacks_plex_dvd_parts_into_one_movie(self):
        result = scan_rows([
            ("Spartacus (1960)/Spartacus (1960) - dvd2.mkv", 3 * GB),
            ("Spartacus (1960)/Spartacus (1960) - dvd1.mkv", 3 * GB),
            ("Gone.with.the.Wind.1939/Gone.with.the.Wind.1939.dvd1.avi", 2 * GB),
            ("Gone.with.the.Wind.1939/Gone.with.the.Wind.1939.dvd2.avi", 2 * GB),
        ])
        by_folder = {u.folder_relpath: u for u in result.units}
        self.assertEqual(len(result.units), 2, [u.id for u in result.units])
        spartacus = by_folder["Spartacus (1960)"]
        self.assertEqual([v.name for v in spartacus.videos],
                         ["Spartacus (1960) - dvd1.mkv", "Spartacus (1960) - dvd2.mkv"])
        self.assertFalse(spartacus.shared_folder)
        gwtw = by_folder["Gone.with.the.Wind.1939"]
        self.assertEqual([v.name for v in gwtw.videos],
                         ["Gone.with.the.Wind.1939.dvd1.avi", "Gone.with.the.Wind.1939.dvd2.avi"])
        idents = identify_units(result.units)
        self.assertEqual(idents[spartacus.id].key, "name:spartacus|1960")
        self.assertEqual(idents[gwtw.id].key, "name:gone with the wind|1939")

    def test_scan_does_not_stack_disc_format_tags(self):
        """DVD5 and DVD9 copies are two copies of the movie, not part 5 and part 9."""
        result = scan_rows([
            ("Movie (2001)/Movie (2001) DVD5.mkv", 3 * GB),
            ("Movie (2001)/Movie (2001) DVD9.mkv", 6 * GB),
        ])
        self.assertEqual(sorted(len(u.videos) for u in result.units), [1, 1])


# ---------------------------------------------------------------------------
# H1: match-id tags in names.parse_name
# ---------------------------------------------------------------------------

class MatchIdTagParseTests(unittest.TestCase):
    def test_plex_examples(self):
        for name, is_file in (("Batman Begins (2005) {imdb-tt0372784}", False),
                              ("Batman Begins (2005) {imdb-tt0372784}.mp4", True)):
            p = parse_name(name, is_file=is_file)
            self.assertEqual((p.title, p.year, p.confidence), ("Batman Begins", 2005, "high"), name)
            self.assertEqual((p.imdb_id, p.tmdb_id), ("tt0372784", None), name)
        p = parse_name("Batman Begins (2005) {tmdb-272}.mp4", is_file=True)
        self.assertEqual((p.title, p.year, p.imdb_id, p.tmdb_id),
                         ("Batman Begins", 2005, None, 272))

    def test_other_tools_forms(self):
        cases = {
            "Up (2009) [imdb-tt1049413]": ("tt1049413", None),
            "Up (2009) [imdbid-tt1049413]": ("tt1049413", None),
            "Up (2009) {imdbid-tt1049413}": ("tt1049413", None),
            "Up (2009) [tmdb-14160]": (None, 14160),
            "Up (2009) [tmdbid-14160]": (None, 14160),
            "Up (2009) [tmdbid=14160]": (None, 14160),
            "Up (2009) { tmdb-14160 }": (None, 14160),
            "Up (2009) {IMDB-TT1049413}": ("tt1049413", None),
        }
        for name, ids in cases.items():
            p = parse_name(name)
            self.assertEqual((p.title, p.year), ("Up", 2009), name)
            self.assertEqual((p.imdb_id, p.tmdb_id), ids, name)

    def test_tag_text_never_reaches_the_title(self):
        cases = {
            "Heat {imdb-tt0113277} (1995)": ("Heat", 1995),
            "Heat [imdb-tt0113277] (1995) [1080p]": ("Heat", 1995),
            "Heat (1995) [1080p] [imdb-tt0113277]": ("Heat", 1995),
            "Heat {imdb-tt0113277}": ("Heat", None),
            "Heat [tmdbid-949]": ("Heat", None),
            "Heat.1995.{imdb-tt0113277}.1080p.BluRay.x264": ("Heat", 1995),
            "Heat.1995.[tmdbid-949].1080p.BluRay.x264": ("Heat", 1995),
        }
        for name, (title, year) in cases.items():
            for is_file, text in ((False, name), (True, name + ".mkv")):
                p = parse_name(text, is_file=is_file)
                self.assertEqual((p.title, p.year), (title, year), text)
                self.assertNotRegex(p.title.lower(), r"imdb|tmdb|tt0", text)
                self.assertTrue(p.imdb_id or p.tmdb_id, text)

    def test_a_tmdb_id_is_never_the_year(self):
        """Many TMDB ids fall in 1900-2027; a bare year inside [tmdb-...] used to win."""
        p = parse_name("Movie 2005 [tmdb-1999]")
        self.assertEqual((p.title, p.year, p.tmdb_id), ("Movie", 2005, 1999))
        p = parse_name("Movie [tmdbid-2001]")
        self.assertEqual((p.title, p.year, p.tmdb_id, p.confidence), ("Movie", None, 2001, "low"))
        p = parse_name("Movie {tmdb-1984}.mkv", is_file=True)
        self.assertEqual((p.title, p.year, p.tmdb_id), ("Movie", None, 1984))

    def test_both_kinds_and_the_first_of_a_kind(self):
        p = parse_name("Movie (2010) {imdb-tt0123456} {tmdb-603}")
        self.assertEqual((p.imdb_id, p.tmdb_id), ("tt0123456", 603))
        p = parse_name("Movie (2010) {imdb-tt0123456} [imdb-tt0999999] {tmdb-5} {tmdb-6}")
        self.assertEqual((p.imdb_id, p.tmdb_id), ("tt0123456", 5))

    def test_edition_and_id_tag_together(self):
        """Plex: the order of the {edition-...} and id tags does not matter."""
        for name in ("Blade Runner (1982) {edition-Final Cut} {imdb-tt0083658}",
                     "Blade Runner (1982) {imdb-tt0083658} {edition-Final Cut}"):
            p = parse_name(name)
            self.assertEqual((p.title, p.year, p.edition, p.imdb_id),
                             ("Blade Runner", 1982, "Final Cut", "tt0083658"), name)

    def test_tag_text_stays_in_release_tags(self):
        p = parse_name("Batman Begins (2005) {imdb-tt0372784} [1080p]")
        self.assertIn("imdb-tt0372784", p.release_tags)
        self.assertIn("1080p", p.release_tags)
        p = parse_name("Batman Begins (2005) [tmdbid-272]")
        self.assertIn("tmdbid-272", p.release_tags)

    def test_things_that_are_not_id_tags(self):
        for name in ("Movie (2010) {tmdb-0272}", "Movie (2010) {imdb-272}",
                     "Movie (2010) {tmdb-tt0372784}", "Movie (2010) {tvdb-81189}",
                     "Movie (2010) {imdb-tt12}", "Movie (2010) [imdb tt0372784]",
                     "Movie (2010) {imdb-tt0372784x}", "Movie (2010) imdb-tt0372784",
                     "Movie (2010) {edition-imdb-tt0372784}", "Kung Fu Panda 3 (2016) 1080p"):
            p = parse_name(name)
            self.assertEqual((p.imdb_id, p.tmdb_id), (None, None), name)

    def test_plan_json_carries_the_new_fields(self):
        data = to_jsonable(parse_name("Up (2009) {tmdb-14160}"))
        self.assertEqual((data["imdb_id"], data["tmdb_id"]), (None, 14160))
        data = to_jsonable(parse_name("Up (2009)"))
        self.assertEqual((data["imdb_id"], data["tmdb_id"]), (None, None))


# ---------------------------------------------------------------------------
# H1: match-id tags in identify.py
# ---------------------------------------------------------------------------

class MatchIdTagIdentifyTests(unittest.TestCase):
    def test_tag_in_folder_and_file(self):
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}",
                         video="Batman Begins (2005) {imdb-tt0372784}.mp4")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.imdb_id, ident.tmdb_id),
                         ("imdb:tt0372784", "tt0372784", None))
        self.assertEqual((ident.source, ident.confidence, ident.notes),
                         (SOURCE_NAME_TAG, "high", []))
        self.assertEqual((ident.title, ident.year), ("Batman Begins", 2005))
        self.assertEqual(name_tag_ids(unit), ("tt0372784", None, False))

    def test_tag_in_the_file_name_only(self):
        unit = make_unit("Heat (1995)", video="Heat (1995) {imdb-tt0113277}.mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source, ident.confidence),
                         ("imdb:tt0113277", "name-tag", "high"))
        self.assertEqual((ident.title, ident.year), ("Heat", 1995))

    def test_tag_in_the_folder_name_only(self):
        unit = make_unit("Up (2009) [tmdbid-14160]", video="Up.2009.1080p.BluRay.x264.mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.tmdb_id, ident.imdb_id), ("tmdb:14160", 14160, None))
        self.assertEqual((ident.title, ident.year), ("Up", 2009))

    def test_imdb_is_the_key_when_both_are_tagged(self):
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784} {tmdb-272}")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.imdb_id, ident.tmdb_id),
                         ("imdb:tt0372784", "tt0372784", 272))

    def test_loose_file_in_the_root(self):
        unit = make_unit("", video="Batman Begins (2005) {tmdb-272}.mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source), ("tmdb:272", "name-tag"))

    def test_shared_folder_tag_is_not_used(self):
        """A folder that holds several movies does not belong to any one of them."""
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}", video="Memento (2000).mkv",
                         shared=True)
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source), ("name:memento|2000", "name-file"))
        self.assertEqual(name_tag_ids(unit), (None, None, False))

    def test_collection_folder_tag_is_not_used(self):
        unit = make_unit("Batman Begins (2005)", container="Batman Collection {tmdb-263}")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.tmdb_id), ("name:batman begins|2005", None))
        self.assertEqual(ident.collection, "Batman")

    def test_folder_and_file_tags_that_disagree(self):
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}",
                         video="Batman Begins (2005) {imdb-tt0468569}.mkv")
        ident = identify_unit(unit)
        self.assertEqual(ident.key, "imdb:tt0372784")          # the folder's tag
        self.assertEqual(ident.confidence, "medium")
        self.assertEqual(ident.notes, [NOTE_TAGS_DIFFER])
        self.assertEqual(name_tag_ids(unit), ("tt0372784", None, True))

    def test_ids_of_different_names_are_never_combined(self):
        """Folder {imdb-...} + file {tmdb-...}: nothing proves they are one movie."""
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}",
                         video="Batman Begins (2005) {tmdb-272}.mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.imdb_id, ident.tmdb_id),
                         ("imdb:tt0372784", "tt0372784", None))
        self.assertEqual((ident.confidence, ident.notes), ("high", []))

    def test_title_and_year_come_from_the_tagged_name(self):
        unit = make_unit("The Dark Knight (2008)",
                         video="Batman Begins (2005) {imdb-tt0372784}.mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.title, ident.year),
                         ("imdb:tt0372784", "Batman Begins", 2005))

    def test_tagged_name_without_a_year_uses_the_best_name(self):
        unit = make_unit("Batman Begins {imdb-tt0372784}", video="Batman Begins (2005).mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.title, ident.year),
                         ("imdb:tt0372784", "Batman Begins", 2005))
        unit = make_unit("{tmdb-272}", video="Batman Begins (2005).mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.title, ident.year), ("tmdb:272", "Batman Begins", 2005))

    def test_edition_still_comes_from_the_names(self):
        unit = make_unit("Blade Runner (1982) {edition-Final Cut} {imdb-tt0083658}")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.edition), ("imdb:tt0083658", "Final Cut"))

    def test_nfo_id_wins_over_an_agreeing_tag(self):
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}",
                         nfo=make_nfo(imdb="tt0372784", tmdb=272, title="Batman Begins", year=2005))
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source, ident.confidence, ident.notes),
                         ("imdb:tt0372784", "nfo", "high", []))

    def test_nfo_id_wins_over_a_different_tag_with_a_note(self):
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}",
                         nfo=make_nfo(imdb="tt0468569", title="Batman Begins", year=2005))
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source), ("imdb:tt0468569", "nfo"))
        self.assertEqual(ident.confidence, "medium")
        self.assertEqual(ident.notes, [NOTE_TAG_NOT_NFO])
        self.assertNotIn(NOTE_NFO_DIFFERENT, ident.notes)
        self.assertTrue(identify.tags_disagree_with_nfo(unit))

    def test_tmdb_tag_against_the_nfo_tmdb_id(self):
        unit = make_unit("Batman Begins (2005) {tmdb-272}",
                         nfo=make_nfo(imdb="tt0372784", tmdb=155, title="Batman Begins", year=2005))
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.tmdb_id, ident.notes),
                         ("imdb:tt0372784", 155, [NOTE_TAG_NOT_NFO]))

    def test_a_tag_of_another_kind_is_not_compared_or_copied(self):
        unit = make_unit("Batman Begins (2005) {tmdb-155}",
                         nfo=make_nfo(imdb="tt0372784", title="Batman Begins", year=2005))
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.tmdb_id, ident.confidence, ident.notes),
                         ("imdb:tt0372784", None, "high", []))
        self.assertFalse(identify.tags_disagree_with_nfo(unit))

    def test_nfo_without_ids_lets_the_tag_decide(self):
        unit = make_unit("Batman Begins (2005) {imdb-tt0372784}",
                         nfo=make_nfo(title="Batman Begins", year=2005,
                                      set_name="Batman Collection"))
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source, ident.collection),
                         ("imdb:tt0372784", "name-tag", "Batman"))

    def test_tagged_units_need_no_online_lookup(self):
        unit = make_unit("Batman Begins {imdb-tt0372784}", video="movie.mkv")
        online = StubLookup()
        idents = identify_units([unit], online=online)
        self.assertEqual(online.calls, [])
        self.assertEqual(idents[unit.id].key, "imdb:tt0372784")
        self.assertEqual(needs_lookup([unit], idents), [])

    def test_untagged_names_are_unchanged(self):
        unit = make_unit("Kung Fu Panda 3 (2016) 720p", video="kfp3.mkv")
        ident = identify_unit(unit)
        self.assertEqual((ident.key, ident.source, ident.confidence),
                         ("name:kung fu panda 3|2016", "name-folder", "medium"))
        self.assertEqual(name_tag_ids(unit), (None, None, False))

    def test_scan_and_identify_the_audit_examples(self):
        """rt_imdb / rt_tmdb / t_titles from the audit, through the real scanner."""
        result = scan_rows([
            ("Batman Begins (2005) {imdb-tt0372784}/Batman Begins (2005) {imdb-tt0372784}.mp4",
             4 * GB),
            ("Heat (1995) {imdb-tt0113277}/Heat (1995) {imdb-tt0113277}.mkv", 4 * GB),
            ("Up (2009) {tmdb-14160}/Up (2009) {tmdb-14160}.mkv", 4 * GB),
        ])
        idents = identify_units(result.units)
        got = sorted((i.key, i.title, i.year, i.source, i.confidence) for i in idents.values())
        self.assertEqual(got, [
            ("imdb:tt0113277", "Heat", 1995, "name-tag", "high"),
            ("imdb:tt0372784", "Batman Begins", 2005, "name-tag", "high"),
            ("tmdb:14160", "Up", 2009, "name-tag", "high"),
        ])

    def test_copies_with_one_tag_are_one_movie_and_different_tags_are_not(self):
        same = [make_unit("Batman Begins (2005) {imdb-tt0372784}", container="A"),
                make_unit("Batman.Begins.2005.1080p.BluRay {imdb-tt0372784}", container="B")]
        remakes = [make_unit("Dune (2021) {imdb-tt1160419}", container="C"),
                   make_unit("Dune (2021) {imdb-tt0087182}", container="D")]
        units = same + remakes
        keys = decide.strong_group_keys(units, identify_units(units))
        self.assertEqual(keys[same[0].id], keys[same[1].id])
        self.assertNotEqual(keys[remakes[0].id], keys[remakes[1].id])


if __name__ == "__main__":
    unittest.main()
