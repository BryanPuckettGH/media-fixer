"""Tests for plexfixer.names (unittest only).

Run: python3 -m unittest tests/test_names.py -v
The real-listing tests print statistics for the integrator and skip when the
private listing is not present.
"""
import collections
import os
import re
import unittest

from plexfixer import names
from plexfixer.models import Kind, ParsedName
from plexfixer.names import (
    art_type,
    classify_file,
    display_title,
    norm_title,
    parse_name,
    sanitize_component,
    split_known_ext,
    strip_part_marker,
    subtitle_info,
    title_similarity,
)

HERE = os.path.dirname(os.path.abspath(__file__))
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")


def load_listing_rows():
    """(relpath, size) rows of the private real listing (header skipped)."""
    rows = []
    with open(REAL_LISTING, encoding="utf-8") as fh:
        next(fh, None)
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            relpath, size, _mtime = line.rsplit("\t", 2)
            rows.append((relpath, int(size)))
    return rows


class ParseNameBasics(unittest.TestCase):
    def check(self, name, title, year, is_file=False, **expected):
        p = parse_name(name, is_file=is_file)
        self.assertIsInstance(p, ParsedName)
        self.assertEqual(p.raw, name)
        self.assertEqual(p.title, title, name)
        self.assertEqual(p.year, year, name)
        self.assertEqual(p.norm_title, norm_title(p.title))
        for key, value in expected.items():
            self.assertEqual(getattr(p, key), value, f"{name}: {key}")
        return p

    def test_simple_folder(self):
        self.check("Kung Fu Panda 3 (2016) 1080p", "Kung Fu Panda 3", 2016,
                   quality="1080p", confidence="high", edition=None, part=None)

    def test_scene_style(self):
        p = self.check("The.Movie.Name.2010.1080p.BluRay.x264-GRP", "The Movie Name", 2010,
                       quality="1080p", confidence="medium")
        self.assertIn("BluRay", p.release_tags)
        self.assertEqual(p.release_tags, ["1080p", "BluRay", "x264", "GRP"])
        p = parse_name("Fantastic Four 2015 1080p BluRay x264 DTS-JYK")
        self.assertEqual(p.release_tags, ["1080p", "BluRay", "x264", "DTS", "JYK"])
        p = parse_name("1917 (2019) [2160p] [4K] [BluRay] [7.1] [YTS.MX]")
        self.assertEqual(p.release_tags, ["2160p", "4K", "BluRay", "7.1", "YTS.MX"])

    def test_scene_keeps_tag_dots(self):
        p = self.check("Movie.Title.2010.1080p.WEB-DL.DD5.1.H.264-GRP.mkv", "Movie Title", 2010,
                       is_file=True)
        self.assertIn("DD5.1", p.release_tags)
        self.assertIn("H.264", p.release_tags)
        p = self.check("Example.Movie.1998.1080p.BluRay.x264.AAC5.1-[YTS.MX].mp4", "Example Movie",
                       1998, is_file=True)
        self.assertIn("YTS.MX", p.release_tags)
        self.assertIn("AAC5.1", p.release_tags)
        p = self.check("Some.Movie.2001.1080p.BluRay.5.1-[YTS.MX]", "Some Movie", 2001)
        self.assertIn("5.1", p.release_tags)

    def test_scene_double_dot_and_numbers(self):
        self.check("Dr..Dolittle.2.2001.1080p.WEBRip.x264.AAC5.1-[YTS.MX].mp4", "Dr. Dolittle 2",
                   2001, is_file=True)
        self.check("Aliens.Vs..Predator.Requiem.2007.1080p.BluRay.x264.AAC5.1-[YTS.MX].mp4",
                   "Aliens Vs. Predator Requiem", 2007, is_file=True)
        self.check("M3GAN.2.0.2025.1080p.BluRay.x264.AAC5.1-[YTS.MX].mp4", "M3GAN 2.0", 2025,
                   is_file=True)

    def test_initialisms(self):
        self.check("R.I.P.D. (2013) 1080p", "R.I.P.D.", 2013)
        self.check("R.I.P.D.2013.1080p.BluRay.x264-GRP", "R.I.P.D.", 2013)
        self.check("S.W.A.T. (2003) 1080p", "S.W.A.T.", 2003)
        self.check("S.W.A.T.2017.720p.WEBRip.x264", "S.W.A.T.", 2017)
        self.check("E.T.the.Extra-Terrestrial.1982.1080p.BluRay", "E.T. the Extra-Terrestrial",
                   1982)
        self.check("E.T. the Extra-Terrestrial (1982) 1080p", "E.T. the Extra-Terrestrial", 1982)

    def test_not_scene_when_few_dots(self):
        self.check("Mr. Deeds (2002) 1080p", "Mr. Deeds", 2002)
        self.check("Crazy, Stupid, Love. (2011) 720p", "Crazy, Stupid, Love.", 2011)
        self.check("Waiting... (2005) 1080p", "Waiting...", 2005)
        self.check("Jackass 3.5 (2011) 720p", "Jackass 3.5", 2011)
        self.check("Kill Bill - Vol. 1 (2003) 1080p", "Kill Bill - Vol. 1", 2003)

    def test_underscores(self):
        self.check("Alien_(1979)_1080p", "Alien", 1979, confidence="high")

    def test_year_brackets(self):
        self.check("Movie [1999] 720p", "Movie", 1999, confidence="high")
        self.check("Se7en ( 1995 )", "Se7en", 1995, confidence="high")
        self.check("Se7en(1995)1080p.BrRip.x264.YIFY.mp4", "Se7en", 1995, is_file=True)
        self.check("Speed Racer (2008) (2023) 1080p", "Speed Racer", 2008)

    def test_year_range_limits(self):
        self.assertIsNone(parse_name("Movie (1899) 720p").year)
        self.assertIsNone(parse_name(f"Movie ({names.MAX_YEAR + 1}) 720p").year)
        self.assertEqual(parse_name(f"Movie ({names.MAX_YEAR}) 720p").year, names.MAX_YEAR)
        self.assertEqual(parse_name("Movie (1900) 720p").year, 1900)

    def test_year_like_first_token(self):
        self.check("2018 Tomb Raider 1080p", "2018 Tomb Raider", None, confidence="low")
        self.check("2012 (2009) 720p", "2012", 2009)
        self.check("1917 (2019) [2160p] [4K] [BluRay] [7.1] [YTS.MX]", "1917", 2019)
        self.check("1917", "1917", None, confidence="low")
        self.check("1917.2019.2160p.4K.BluRay.x265.10bit.AAC7.1-[YTS.MX].mkv", "1917", 2019,
                   is_file=True)

    def test_last_bare_year(self):
        self.check("Blade.Runner.2049.2017.2160p.BluRay", "Blade Runner 2049", 2017)
        self.check("Wonder.Woman.1984.2020.1080p.WEBRip", "Wonder Woman 1984", 2020)
        self.check("Dracula.2000.2000.1080p", "Dracula 2000", 2000)
        self.check("Midsommar 2019", "Midsommar", 2019, confidence="medium")

    def test_bare_year_after_tags_is_ignored(self):
        self.check("South Park S019E07  2015 HDTV x264 - FUM", "South Park", None,
                   confidence="low")

    def test_year_range_is_not_a_year(self):
        self.check("The Lion King Trilogy 1994-2004", "The Lion King Trilogy 1994-2004", None)

    def test_title_keeps_dashes_and_parens(self):
        self.check("X-Men - Apocalypse (2016) 1080p", "X-Men - Apocalypse", 2016)
        self.check("Birds of Prey (and the Fantabulous Emancipation of One Harley Quinn) (2020) "
                   "1080p", "Birds of Prey (and the Fantabulous Emancipation of One Harley Quinn)",
                   2020)
        self.check("Selena (1997) (1080p AMZN WEB-DL x265 HEVC 10bit EAC3 6.0 FreetheFish)",
                   "Selena", 1997)

    def test_title_drops_brackets_and_number_parens(self):
        self.check("Scary Movie [Quadrilogy]", "Scary Movie", None)
        self.check("Ghostbusters - Afterlife (16) 2160p", "Ghostbusters - Afterlife", None)
        self.check("[REC] (2007) 1080p", "[REC]", 2007)

    def test_release_group_suffix_without_year(self):
        self.check("Jackass-All Movies, Series And Extras-RARBG",
                   "Jackass-All Movies, Series And Extras", None)
        self.check("Pixels 1080p", "Pixels", None, quality="1080p", confidence="low")
        self.check("RARBG 720p", "RARBG", None)

    def test_no_title_text_never_raises(self):
        for name in ("", " ", "1080p", "[YTS.MX]", "....", "()", ".DS_Store", "-"):
            p = parse_name(name)
            self.assertEqual(p.confidence, "low")
            parse_name(name, is_file=True)

    def test_confidence(self):
        self.assertEqual(parse_name("Kung Fu Panda (2008) 720p").confidence, "high")
        self.assertEqual(parse_name("Kung Fu Panda 2008 720p").confidence, "medium")
        self.assertEqual(parse_name("Kung Fu Panda 720p").confidence, "low")

    def test_display_casing_applied(self):
        self.check("interstellar.2014.2160p.uhd.bluray.x265-terminal", "Interstellar", 2014)
        self.check("HARRY POTTER THE DEATHLY HALLOWS PART1 2010.mp4",
                   "Harry Potter the Deathly Hallows Part1", 2010, is_file=True, part=None)


class ParseNameRoundTrip(unittest.TestCase):
    """Tidy names built from a parse (as organize will build them) parse back the same."""

    SOURCES = (
        "Top Gun - Maverick - IMAX (2022) 2160p", "Alien DC (1979) [1080p]",
        "South Park - Bigger, Longer & Uncut - Uncut (1999) 1080p", "The Final Cut (2004) 1080p",
        "Gladiator Extended - Extended Edition (2000) 1080p", "R.I.P.D. (2013) 1080p",
        "Jackass 3.5 (2011) 720p", "Wonder.Woman.1984.2020.1080p.WEBRip", "2012 (2009) 720p",
        "Harry Potter And The Deathly Hallows Part 1 (2010) [2160p] [4K] [BluRay] [YTS.MX]",
        "X-Men - Apocalypse (2016) 1080p", "M3GAN.2.0.2025.1080p.BluRay.x264.AAC5.1-[YTS.MX]",
    )

    def test_round_trip(self):
        for source in self.SOURCES:
            p = parse_name(source)
            tidy = sanitize_component(f"{p.title} ({p.year})"
                                      + (f" {{edition-{p.edition}}}" if p.edition else ""))
            for name, is_file in ((tidy, False), (tidy + ".mkv", True),
                                  (tidy + " - 2160p.mkv", True), (tidy + " - pt2.mkv", True)):
                back = parse_name(name, is_file=is_file)
                self.assertEqual((back.title, back.year, back.edition, back.confidence),
                                 (p.title, p.year, p.edition, "high"), name)
            self.assertEqual(parse_name(tidy + " - pt2.mkv", is_file=True).part, 2)
            self.assertEqual(parse_name(tidy + " - 2160p.mkv", is_file=True).quality, "2160p")


class ParseNameFiles(unittest.TestCase):
    def test_extension_stripping(self):
        self.assertEqual(split_known_ext("X.mp4.part"), ("X", ".mp4.part"))
        self.assertEqual(split_known_ext("Movie (2010).en.srt"), ("Movie (2010).en", ".srt"))
        self.assertEqual(split_known_ext("Jackass 3.5"), ("Jackass 3.5", ""))
        p = parse_name("Kung Fu Panda (2008) 720p-poster.jpg", is_file=True)
        self.assertEqual((p.title, p.year, p.quality), ("Kung Fu Panda", 2008, "720p"))
        p = parse_name("Kung Fu Panda (2008) 720p.nfo", is_file=True)
        self.assertEqual((p.title, p.year), ("Kung Fu Panda", 2008))
        p = parse_name("Example.Movie.1998.1080p.BluRay.x264.AAC5.1-[YTS.MX].mp4.part", is_file=True)
        self.assertEqual((p.title, p.year), ("Example Movie", 1998))

    def test_folder_name_extension_not_stripped(self):
        self.assertEqual(parse_name("Jackass 3.5 (2011) 720p").title, "Jackass 3.5")


class ParseNameEditions(unittest.TestCase):
    def edition(self, name):
        return parse_name(name).edition

    def test_spec_edition_list(self):
        cases = {
            "Movie Directors Cut (2000) 1080p": "Director's Cut",
            "Movie Director's Cut (2000) 1080p": "Director's Cut",
            "Movie - Director's Cut (2000) 1080p": "Director's Cut",
            "Movie Extended (2000) 1080p": "Extended Edition",
            "Movie Extended Cut (2000) 1080p": "Extended Edition",
            "Movie - Extended Edition (2000) 1080p": "Extended Edition",
            "Movie - Unrated (2000) 1080p": "Unrated",
            "Movie Uncut (2000) 1080p": "Uncut",
            "Movie - IMAX (2000) 1080p": "IMAX",
            "Movie Super Duper Cut (2000) 1080p": "Super Duper Cut",
            "Movie Ultimate Cut (2000) 1080p": "Ultimate Cut",
            "Movie Ultimate Edition (2000) 1080p": "Ultimate Edition",
            "Movie Special Edition (2000) 1080p": "Special Edition",
            "Movie Final Cut (2000) 1080p": "Final Cut",
            "Apocalypse Now Redux (1979) 1080p": "Redux",
            "Mad Max Fury Road Black and Chrome (2015) 1080p": "Black and Chrome",
            "Mad Max Fury Road Black & Chrome Edition (2015) 1080p": "Black and Chrome",
            "Movie Criterion (2000) 1080p": "Criterion",
            "Movie (2000) [Criterion Collection] 1080p": "Criterion",
        }
        for name, edition in cases.items():
            p = parse_name(name)
            self.assertEqual(p.edition, edition, name)
            self.assertNotIn(edition.split()[0].lower(), p.title.lower().replace("mad max", ""),
                             name)

    def test_task_examples(self):
        p = parse_name("Alien DC (1979) [1080p]")
        self.assertEqual((p.title, p.year, p.edition), ("Alien", 1979, "Director's Cut"))
        p = parse_name("Deadpool 2 Super Duper Cut (2018) 1080p")
        self.assertEqual((p.title, p.year, p.edition), ("Deadpool 2", 2018, "Super Duper Cut"))
        p = parse_name("Top Gun - Maverick - IMAX (2022) 2160p")
        self.assertEqual((p.title, p.year, p.edition), ("Top Gun - Maverick", 2022, "IMAX"))
        p = parse_name("The Fault In Our Stars (2014) [THEATRICAL] [2160p] [4K] [WEB] [5.1] "
                       "[YTS.MX]")
        self.assertEqual((p.title, p.year, p.edition), ("The Fault In Our Stars", 2014, None))

    def test_theatrical_and_remastered_are_not_editions(self):
        p = parse_name("Movie - Theatrical (2000) 1080p")
        self.assertEqual((p.title, p.edition), ("Movie", None))
        p = parse_name("Shaun of the Dead - Remastered (2004) 1080p")
        self.assertEqual((p.title, p.edition), ("Shaun of the Dead", None))
        self.assertIsNone(self.edition("Moneyball (2011) [REMASTERED] [2160p] [4K] [WEB]"))

    def test_editions_in_tags(self):
        self.assertEqual(self.edition("Kingdom Of Heaven (2005) [DC] [2160p] [4K] [BluRay] "),
                         "Director's Cut")
        self.assertEqual(self.edition("Sucker Punch (2011) [EXTENDED CUT] [2160p] [4K] [WEB]"),
                         "Extended Edition")
        self.assertEqual(self.edition("Superbad (2007) [UNRATED] [1080p] [BluRay] [5.1] [YTS.MX]"),
                         "Unrated")
        p = parse_name("Legend.1985.DC.1080p.BluRay.x264.YIFY.mp4", is_file=True)
        self.assertEqual((p.title, p.edition), ("Legend", "Director's Cut"))
        p = parse_name("Alien.Directors.Cut.1979.1080p.BRrip.x264.GAZ.YIFY.mp4", is_file=True)
        self.assertEqual((p.title, p.edition), ("Alien", "Director's Cut"))
        p = parse_name("X-Men.Days.of.Future.Past.2014.The.Rogue.Cut.1080p.BluRay.AC3.x264-ETRG")
        self.assertEqual((p.title, p.year, p.edition),
                         ("X-Men Days of Future Past", 2014, "Rogue Cut"))

    def test_same_edition_spelled_twice(self):
        p = parse_name("Gladiator Extended - Extended Edition (2000) 1080p")
        self.assertEqual((p.title, p.edition), ("Gladiator", "Extended Edition"))
        p = parse_name("Pearl Harbor Director's Cut - Director's Cut (2001) 720p")
        self.assertEqual((p.title, p.edition), ("Pearl Harbor", "Director's Cut"))
        p = parse_name("Sin City EXTENDED and - Extended Edition (2005) 1080p")
        self.assertEqual((p.title, p.edition), ("Sin City", "Extended Edition"))
        # two spellings of the same edition compare equal
        self.assertEqual(self.edition("Independence Day (1996) [EXTENDED] [2160p] [4K]"),
                         self.edition("Independence Day - Extended Edition (1996) 2160p"))

    def test_edition_word_that_belongs_to_the_title(self):
        p = parse_name("South Park - Bigger, Longer & Uncut - Uncut (1999) 1080p")
        self.assertEqual((p.title, p.edition), ("South Park - Bigger, Longer & Uncut", "Uncut"))
        p = parse_name("The Final Cut (2004) 1080p")
        self.assertEqual((p.title, p.edition), ("The Final Cut", None))
        p = parse_name("Uncut Gems (2019) 1080p")
        self.assertEqual((p.title, p.edition), ("Uncut Gems", None))

    def test_dc_only_as_a_standalone_token(self):
        p = parse_name("DC League of Super-Pets (2022) 1080p")
        self.assertEqual((p.title, p.edition), ("DC League of Super-Pets", None))
        p = parse_name("Batman DC")
        self.assertEqual((p.title, p.edition), ("Batman DC", None))
        p = parse_name("Alien DC 1080p")
        self.assertEqual((p.title, p.edition), ("Alien", "Director's Cut"))

    def test_plex_edition_braces(self):
        p = parse_name("Movie (2010) {edition-Director's Cut} 1080p")
        self.assertEqual((p.title, p.year, p.edition), ("Movie", 2010, "Director's Cut"))
        p = parse_name("Movie (2010) {edition-Directors Cut}")
        self.assertEqual(p.edition, "Director's Cut")
        p = parse_name("Movie (2010) {edition-Fan Edit} {imdb-tt0123456}")
        self.assertEqual((p.title, p.edition), ("Movie", "Fan Edit"))
        self.assertIn("imdb-tt0123456", p.release_tags)
        self.assertEqual((p.imdb_id, p.tmdb_id), ("tt0123456", None))

    def test_collectors_edition_is_not_an_edition(self):
        p = parse_name("Aliens (1986) [ULTIMATE COLLECTOR'S EDITION BLURAY] [1080p] [BluRay] "
                       "[5.1] [YTS.MX]")
        self.assertEqual((p.title, p.year, p.edition), ("Aliens", 1986, None))


class ParseNameQualityAndParts(unittest.TestCase):
    def test_quality_labels(self):
        cases = {
            "Movie (2000) 2160p": "2160p", "Movie (2000) [4K]": "2160p",
            "Movie (2000) UHD": "2160p", "Movie (2000) 1080p": "1080p",
            "Movie (2000) 720P": "720p", "Movie (2000) 720p": "720p",
            "Movie (2000) 576p": "576p", "Movie (2000) 480p": "480p",
            "Movie (2000) 360p": "360p", "Movie (2000) 240p": "240p",
            "Movie (2000) 140p": "144p", "Movie (2000) 144p": "144p",
            "Movie (2000) 288p": "240p", "Movie (2000) 1080i": "1080p",
            "Movie (2000) [2160P.HULU]": "2160p", "Movie (2000)": None,
            "Movie.2000.x264.AAC5.1": None,
        }
        for name, label in cases.items():
            self.assertEqual(parse_name(name).quality, label, name)

    def test_part_markers(self):
        cases = {
            "Movie (2001) cd1.avi": 1, "Movie (2001) cd 2.avi": 2, "Movie (2001) part1.avi": 1,
            "Movie (2001) part 2.avi": 2, "Movie (2001) pt1.mkv": 1, "Movie (2001) disc1.mkv": 1,
            "Movie (2001) disk 2.mkv": 2, "Movie.2001.DVDRip.XviD.CD1-GRP.avi": 1,
            "Movie (2001) - pt2.mkv": 2, "Movie cd2.avi": 2, "Movie 1080p part2.mkv": 2,
            "Movie (2001).avi": None, "Movie (2001) DVD5.mkv": None,
            "Movie (2001) - dvd1.mkv": 1, "Movie (2001) DVD2.mkv": 2, "Movie dvd2.avi": 2,
            "Movie.2001.dvd1.avi": 1, "Movie (2001) DVD9.mkv": None,
            "Movie (2001) DVDRip.mkv": None,
        }
        for name, part in cases.items():
            p = parse_name(name, is_file=True)
            self.assertEqual(p.part, part, name)
            self.assertEqual(p.title, "Movie", name)

    def test_part_in_a_real_title_is_kept(self):
        p = parse_name("Harry Potter And The Deathly Hallows Part 1 (2010) [2160p] [4K] [BluRay] "
                       "[HDR] [5.1] [YTS.MX]")
        self.assertEqual((p.title, p.year, p.part),
                         ("Harry Potter And The Deathly Hallows Part 1", 2010, None))
        p = parse_name("The Hunger Games Mockingjay Part 2 1080p")
        self.assertEqual((p.title, p.part), ("The Hunger Games Mockingjay Part 2", None))
        p = parse_name("The Twilight Saga - Breaking Dawn - Part 1 (2011) 1080p")
        self.assertEqual((p.title, p.part), ("The Twilight Saga - Breaking Dawn - Part 1", None))

    def test_spec_part_example(self):
        p = parse_name("Movie (2001) cd2.avi", is_file=True)
        self.assertEqual((p.title, p.year, p.part), ("Movie", 2001, 2))

    def test_strip_part_marker(self):
        self.assertEqual(strip_part_marker("Movie (2001) cd2"), ("Movie (2001)", 2))
        self.assertEqual(strip_part_marker("Movie.Part.1"), ("Movie", 1))
        self.assertEqual(strip_part_marker("Movie (2001) - pt 3"), ("Movie (2001)", 3))
        self.assertEqual(strip_part_marker("Movie (2001) - dvd2"), ("Movie (2001)", 2))
        self.assertEqual(strip_part_marker("Movie (2001) DVD5"), ("Movie (2001) DVD5", None))
        self.assertEqual(strip_part_marker("HARRY POTTER THE DEATHLY HALLOWS PART1 2010"),
                         ("HARRY POTTER THE DEATHLY HALLOWS PART1 2010", None))
        self.assertEqual(strip_part_marker("cd1"), ("cd1", None))


class ParseNameTaskExpectations(unittest.TestCase):
    """The specific expectations listed in the task."""

    def expect(self, name, title, year, is_file=False, **extra):
        p = parse_name(name, is_file=is_file)
        self.assertEqual(p.title, title, name)
        self.assertEqual(p.year, year, name)
        for key, value in extra.items():
            self.assertEqual(getattr(p, key), value, f"{name}: {key}")

    def test_number_titles(self):
        self.expect("1917 (2019) [2160p] [4K] [BluRay] [7.1] [YTS.MX]", "1917", 2019)
        self.expect("2012 (2009) 720p", "2012", 2009)
        self.expect("2001 - A Space Odyssey (1968) 2160p", "2001 - A Space Odyssey", 1968)
        self.expect("21 (2008) [1080p] [BluRay] [5.1] [YTS.MX]", "21", 2008)
        self.expect("2018 Tomb Raider 1080p", "2018 Tomb Raider", None, confidence="low")
        self.expect("10 Things I Hate About You (1999) 720p", "10 Things I Hate About You", 1999)

    def test_scene_folders(self):
        self.expect("Fantastic Four 2015 1080p BluRay x264 DTS-JYK", "Fantastic Four", 2015,
                    confidence="medium")
        self.expect("The.Sisterhood.of.the.Traveling.Pants.2.2008.BluRay.720P.AC3.x264-CHD",
                    "The Sisterhood of the Traveling Pants 2", 2008, quality="720p")

    def test_named_folders(self):
        self.expect("R.I.P.D. (2013) 1080p", "R.I.P.D.", 2013)
        self.expect("Alien DC (1979) [1080p]", "Alien", 1979, edition="Director's Cut")
        self.expect("Deadpool 2 Super Duper Cut (2018) 1080p", "Deadpool 2", 2018,
                    edition="Super Duper Cut")
        self.expect("Top Gun - Maverick - IMAX (2022) 2160p", "Top Gun - Maverick", 2022,
                    edition="IMAX")
        self.expect("The Fault In Our Stars (2014) [THEATRICAL] [2160p] [4K] [WEB] [5.1] [YTS.MX]",
                    "The Fault In Our Stars", 2014, edition=None)
        self.expect("Harry Potter And The Deathly Hallows Part 1 (2010) [2160p] [4K] [BluRay] "
                    "[HDR] [5.1] [YTS.MX]", "Harry Potter And The Deathly Hallows Part 1", 2010,
                    part=None)
        self.expect("Movie (2001) cd2.avi", "Movie", 2001, is_file=True, part=2)
        self.expect("Side Effects (2013) NTSC DVDR R1 Eng Spa Fr NL Subs", "Side Effects", 2013)
        self.expect("Charlie Chaplin The Gold Rush (1925) 720p", "Charlie Chaplin The Gold Rush",
                    1925)
        self.expect("Hit Man (2023) [1080p] [WEBRip] [x265] [10bit] [5.1] [YTS.MX]", "Hit Man",
                    2023)

    def test_file_names(self):
        self.expect("Example.Movie.1998.1080p.BluRay.x264.AAC5.1-[YTS.MX].mp4", "Example Movie", 1998,
                    is_file=True)
        self.expect("Deadpool.Wolverine.2024.2160p.4K.WEB.x265.10bit.AAC5.1-[YTS.MX].mkv",
                    "Deadpool Wolverine", 2024, is_file=True, quality="2160p")


class NormTitleTests(unittest.TestCase):
    def test_xmen_variants_join(self):
        for title in ("X-Men - Apocalypse", "X Men 2", "xmen.days.of.future.past", "X-Men",
                      "X Men", "x-men"):
            self.assertTrue(norm_title(title).startswith("xmen"), title)
        self.assertEqual(norm_title("X-Men"), norm_title("X Men"))
        self.assertEqual(norm_title("X-Men"), norm_title("xmen"))
        self.assertEqual(norm_title("X-Men - Apocalypse"), "xmen apocalypse")
        self.assertEqual(norm_title("X Men Apocalypse"), "xmen apocalypse")

    def test_joining_does_not_touch_words(self):
        self.assertEqual(norm_title("A Beautiful Mind"), "a beautiful mind")
        self.assertEqual(norm_title("I Robot"), "i robot")
        self.assertEqual(norm_title("Spider-Man"), "spider man")
        self.assertEqual(norm_title("The A-Team"), norm_title("The A Team"))
        self.assertEqual(norm_title("D-Day - Normandy 1944"), norm_title("D Day - Normandy 1944"))

    def test_task_equalities(self):
        self.assertEqual(norm_title("Alien - Covenant"), norm_title("Alien Covenant"))
        self.assertEqual(norm_title("Avengers - Age of Ultron"), norm_title("Avengers Age of Ultron"))
        self.assertEqual(norm_title("Poison Ivy II"), norm_title("Poison Ivy 2"))
        self.assertEqual(norm_title("Poison Ivy II"), "poison ivy 2")
        self.assertEqual(norm_title("Fast and Furious 7"), norm_title("Fast & Furious 7"))
        self.assertNotEqual(norm_title("Kung Fu Panda"), norm_title("Kung Fu Panda 2"))
        self.assertNotEqual(norm_title("Percy Jackson - Sea of Monsters"),
                            norm_title("Percy Jackson & the Olympians - The Lightning Thief"))

    def test_spec_rules(self):
        self.assertEqual(norm_title("Léon - The Professional"), "leon the professional")
        self.assertEqual(norm_title("Pokémon Detective Pikachu"), "pokemon detective pikachu")
        self.assertEqual(norm_title("Schindler's List"), norm_title("Schindlers List"))
        self.assertEqual(norm_title("Schindler’s List"), "schindlers list")
        self.assertEqual(norm_title("Monsters, Inc."), "monsters inc")
        self.assertEqual(norm_title("Once Upon a Time… in Hollywood"),
                         "once upon a time in hollywood")
        self.assertEqual(norm_title("  Many   Spaces  "), "many spaces")
        self.assertEqual(norm_title(""), "")

    def test_roman_numerals(self):
        self.assertEqual(norm_title("Rocky II"), "rocky 2")
        self.assertEqual(norm_title("Rocky V"), "rocky 5")
        self.assertEqual(norm_title("Saw X"), "saw 10")
        self.assertEqual(norm_title("The Land Before Time XIV Journey Of The Brave"),
                         "the land before time 14 journey of the brave")
        self.assertEqual(norm_title("Star Wars Episode IV A New Hope"),
                         "star wars episode 4 a new hope")
        self.assertEqual(norm_title("Batman v Superman - Dawn of Justice"),
                         "batman v superman dawn of justice")
        self.assertEqual(norm_title("Godzilla X Kong The New Empire"),
                         "godzilla x kong the new empire")
        self.assertEqual(norm_title("Star Wars - Episode I - The Phantom Menace"),
                         "star wars episode i the phantom menace")

    def test_initialisms_and_parts(self):
        self.assertEqual(norm_title("R.I.P.D."), "ripd")
        self.assertEqual(norm_title("E.T. the Extra-Terrestrial"), "et the extra terrestrial")
        self.assertEqual(norm_title("Deathly Hallows Part1"), norm_title("Deathly Hallows Part 1"))


class DisplayTitleTests(unittest.TestCase):
    def test_lower_scene_titles(self):
        self.assertEqual(display_title("the sisterhood of the traveling pants 2"),
                         "The Sisterhood of the Traveling Pants 2")
        self.assertEqual(display_title("the lord of the rings - the two towers"),
                         "The Lord of the Rings - The Two Towers")
        self.assertEqual(display_title("spider-man no way home"), "Spider-Man No Way Home")
        self.assertEqual(display_title("rocky ii"), "Rocky II")
        self.assertEqual(display_title("charlie's angels"), "Charlie's Angels")
        self.assertEqual(display_title("jackass 3d"), "Jackass 3D")

    def test_upper_scene_titles(self):
        self.assertEqual(display_title("HARRY POTTER COMPLETE SAGA"), "Harry Potter Complete Saga")
        self.assertEqual(display_title("SAW VII THE FINAL CHAPTER"), "Saw VII the Final Chapter")

    def test_left_alone(self):
        for title in ("X-Men - Apocalypse", "IF", "RV", "M3GAN", "RED 2", "WALL E",
                      "BlacKkKlansman", "SAW VII The Final Chapter", "R.I.P.D.", "1917", ""):
            self.assertEqual(display_title(title), title)

    def test_idempotent(self):
        once = display_title("the dark knight rises")
        self.assertEqual(display_title(once), once)


class SanitizeComponentTests(unittest.TestCase):
    def test_task_examples(self):
        self.assertEqual(sanitize_component("Top Gun: Maverick"), "Top Gun - Maverick")
        self.assertEqual(sanitize_component("Mission: Impossible - Fallout"),
                         "Mission - Impossible - Fallout")
        what_if = sanitize_component("What If...?")
        self.assertFalse(what_if.endswith("?") or what_if.endswith("."), what_if)
        self.assertEqual(what_if, "What If")
        self.assertEqual(sanitize_component("CON"), "CON_")
        self.assertEqual(sanitize_component("Harry Potter "), "Harry Potter")

    def test_characters(self):
        self.assertEqual(sanitize_component("AC/DC Live"), "AC-DC Live")
        self.assertEqual(sanitize_component("Back\\Slash"), "Back-Slash")
        self.assertEqual(sanitize_component("Time 10:30"), "Time 10-30")
        self.assertEqual(sanitize_component('Say "Hi"'), "Say 'Hi'")
        self.assertEqual(sanitize_component("a*b<c>d|e?"), "abcde")
        self.assertEqual(sanitize_component("Icon\r"), "Icon")
        self.assertEqual(sanitize_component("Tab\there"), "Tabhere")
        self.assertEqual(sanitize_component("Too    many   spaces"), "Too many spaces")
        self.assertEqual(sanitize_component("...hidden"), "hidden")

    def test_reserved_names(self):
        for name, expected in (("con", "con_"), ("PRN", "PRN_"), ("aux", "aux_"), ("NUL", "NUL_"),
                               ("COM1", "COM1_"), ("lpt9", "lpt9_"), ("CON.txt", "CON_.txt"),
                               ("nul.mkv", "nul_.mkv")):
            self.assertEqual(sanitize_component(name), expected)
        self.assertEqual(sanitize_component("COM10"), "COM10")
        self.assertEqual(sanitize_component("Console"), "Console")

    def test_never_empty(self):
        for name in ("", "   ", "...", "??", ":", None):
            out = sanitize_component(name)
            self.assertTrue(out)
            self.assertNotIn(out, (".", ".."))

    def test_length_limit_keeps_extension(self):
        long_name = "A" * 300 + ".mkv"
        out = sanitize_component(long_name)
        self.assertLessEqual(len(out), names.MAX_COMPONENT_CHARS)
        self.assertTrue(out.endswith(".mkv"))
        out = sanitize_component("B" * 200)
        self.assertEqual(len(out), names.MAX_COMPONENT_CHARS)
        out = sanitize_component("映" * 140)  # 3 bytes each in UTF-8
        self.assertLessEqual(len(out.encode("utf-8")), names.MAX_COMPONENT_BYTES)
        out = sanitize_component("Word " * 40)
        self.assertFalse(out.endswith(" "))

    def test_is_stable(self):
        for name in ("Top Gun: Maverick", "What If...?", "CON", "Harry Potter "):
            once = sanitize_component(name)
            self.assertEqual(sanitize_component(once), once)


class TitleSimilarityTests(unittest.TestCase):
    def test_range_and_identity(self):
        self.assertEqual(title_similarity("kung fu panda", "kung fu panda"), 1.0)
        self.assertEqual(title_similarity("", "kung fu panda"), 0.0)
        self.assertEqual(title_similarity("kung fu panda", ""), 0.0)
        for a, b in (("abc", "xyz"), ("the matrix", "the matrix reloaded"), ("a", "b")):
            score = title_similarity(a, b)
            self.assertGreaterEqual(score, 0.0)
            self.assertLessEqual(score, 1.0)

    def test_symmetric(self):
        pairs = (("iron man 1", "iron man"), ("the lion king", "lion king 1"),
                 ("starship troopers 2 hero of the federation sci fi",
                  "starship troopers 2 hero of the federation"))
        for a, b in pairs:
            self.assertEqual(title_similarity(a, b), title_similarity(b, a))

    def test_possible_duplicates_score_high(self):
        self.assertGreaterEqual(title_similarity(norm_title("Iron Man 1"), norm_title("Iron Man")),
                                0.85)
        self.assertGreaterEqual(title_similarity(norm_title("Lion King 1"),
                                                 norm_title("The Lion King")), 0.85)
        self.assertGreaterEqual(title_similarity(
            norm_title("Starship Troopers 2 Hero Of The Federation Sci Fi"),
            norm_title("Starship Troopers 2 - Hero of the Federation")), 0.85)

    def test_sequels_score_low(self):
        self.assertLess(title_similarity("kung fu panda", "kung fu panda 2"), 0.85)
        self.assertLess(title_similarity("iron man", "iron man 2"), 0.85)
        self.assertLess(title_similarity(
            norm_title("Harry Potter and the Deathly Hallows Part 1"),
            norm_title("Harry Potter and the Deathly Hallows Part 2")), 0.85)
        self.assertLess(title_similarity(
            norm_title("Percy Jackson - Sea of Monsters"),
            norm_title("Percy Jackson & the Olympians - The Lightning Thief")), 0.85)

    def test_same_movie_differently_written_stays_above_half(self):
        self.assertGreater(title_similarity(norm_title("Fast and Furious 7"),
                                            norm_title("Furious 7")), 0.5)


class ClassifyFileTests(unittest.TestCase):
    def kind(self, name, size=1000, in_dir=None):
        return classify_file(name, size, in_dir)

    def test_task_examples(self):
        self.assertEqual(self.kind("Example Movie 480p-sample.avi", 35000000),
                         (Kind.SAMPLE, None))
        self.assertEqual(self.kind("www.YTS.MX.jpg", 53226), (Kind.JUNK, None))
        self.assertEqual(self.kind("YTSProxies.com.txt", 473), (Kind.JUNK, None))
        self.assertEqual(self.kind("YTSYifyUP... (TOR).txt", 473), (Kind.JUNK, None))
        self.assertEqual(self.kind(".DS_Store", 825348), (Kind.SYSTEM, None))
        self.assertEqual(self.kind("X.mp4.part", 10 ** 9), (Kind.PARTIAL, None))
        self.assertEqual(self.kind("www.YTS.MX.jpg.part", 53226), (Kind.PARTIAL, None))
        self.assertEqual(self.kind("Movie-trailer.mkv", 10 ** 8), (Kind.EXTRA, "trailer"))
        self.assertEqual(self.kind("Kung Fu Panda (2008) 720p-poster.jpg"), (Kind.ARTWORK, None))
        self.assertEqual(self.kind("Kung Fu Panda (2008) 720p.nfo"), (Kind.NFO, None))
        self.assertEqual(self.kind("Movie.en.forced.srt"), (Kind.SUBTITLE, None))

    def test_samples(self):
        for name in ("Movie-sample.mkv", "Movie.sample.mkv", "Movie sample.mp4", "sample.avi",
                     "Sample.avi", "SaMple.avi", "Movie [sample].mkv", "Lion King 1 1994_sample.mp4",
                     "Anger.Management.2003.1080p.BluRay.x264.AC3-ETRG.Sample.mp4"):
            self.assertEqual(self.kind(name, 30 * 1024 * 1024), (Kind.SAMPLE, None), name)
        self.assertEqual(self.kind("interstellar.mkv", 10 ** 8, "Sample"), (Kind.SAMPLE, None))
        self.assertEqual(self.kind("clip.mkv", 10 ** 8, "Samples"), (Kind.SAMPLE, None))
        self.assertEqual(self.kind("clip.mp4", 10 ** 8, "Info-Samples"), (Kind.SAMPLE, None))
        # "sample" inside a word is not a sample
        self.assertEqual(self.kind("Samplers (2010).mkv", 10 ** 9), (Kind.VIDEO, None))
        # a huge file that only mentions "sample" is a real movie
        self.assertEqual(self.kind("The Sample (2020) 1080p.mkv", 3 * 10 ** 9), (Kind.VIDEO, None))
        # non-video files in a sample folder keep their own kind
        self.assertEqual(self.kind("Movie.nfo", 100, "Sample"), (Kind.NFO, None))

    def test_extras_dirs(self):
        dirs = {
            "Extras": "other", "Featurettes": "featurette", "Behind The Scenes": "behindthescenes",
            "Deleted Scenes": "deleted", "Interviews": "interview", "Scenes": "scene",
            "Shorts": "short", "Trailers": "trailer", "Other": "other", "Specials": "other",
            "trailers": "trailer",
        }
        for dirname, extra in dirs.items():
            self.assertEqual(self.kind("Something.mkv", 10 ** 8, dirname), (Kind.EXTRA, extra),
                             dirname)
        self.assertEqual(self.kind("Something.mkv", 10 ** 8, "Movie (2000)/Extras"),
                         (Kind.EXTRA, "other"))
        self.assertEqual(self.kind("Something.mkv", 10 ** 9, "Subs"), (Kind.VIDEO, None))
        # torrent text files in real "Other" folders stay junk
        self.assertEqual(self.kind("Torrent downloaded from Demonoid.com.txt", 47, "Other"),
                         (Kind.JUNK, None))
        self.assertEqual(self.kind("AhaShare.com.txt", 59, "Other"), (Kind.JUNK, None))
        self.assertEqual(self.kind("Movie.en.srt", 100, "Featurettes"), (Kind.SUBTITLE, None))

    def test_extras_suffixes(self):
        for suffix in ("trailer", "featurette", "behindthescenes", "deleted", "interview", "scene",
                       "short", "other"):
            self.assertEqual(self.kind(f"Movie (2000)-{suffix}.mp4", 10 ** 8), (Kind.EXTRA, suffix))
        self.assertEqual(self.kind("Movie (2000)-Trailer.mp4", 10 ** 8), (Kind.EXTRA, "trailer"))

    def test_partial(self):
        for name in ("Movie.mkv.part", "Movie.mp4.!qb", "Movie.crdownload", "YTSProxies.com.txt.part",
                     "x.tmp"):
            self.assertEqual(self.kind(name), (Kind.PARTIAL, None), name)

    def test_junk(self):
        for name in ("RARBG.txt", "RARBG.com.txt", "RARBG_DO_NOT_MIRROR.exe", "Movie.url",
                     "Visit.website", "Shortcut.lnk", "setup.exe",
                     "Torrent downloaded from Demonoid.com.txt", "Torrent Downloaded From ExtraTorrent.cc.txt",
                     "Torrent Downloaded From     UIndex.org      .txt",
                     "[TGx]Downloaded from torrentgalaxy.to .txt", "YIFYStatus.com.txt",
                     "WWW.YIFY-TORRENTS.COM.jpg", "YTS.BZ - Official site.jpg", "www.YTS.AG.jpg",
                     "NEW upcoming releases by Xclusive.txt", "Encoded by JoyBell.txt"):
            self.assertEqual(self.kind(name), (Kind.JUNK, None), name)

    def test_promo_videos(self):
        self.assertEqual(self.kind("ETRG.mp4", 1500000), (Kind.JUNK, None))
        self.assertEqual(self.kind("RARBG.com.mp4", 1000000), (Kind.JUNK, None))
        # a big file is never treated as a promo
        self.assertEqual(self.kind("RARBG.com.mp4", 2 * 10 ** 9), (Kind.VIDEO, None))
        # release names with YTS tags are normal videos
        self.assertEqual(self.kind("Example.Movie.1998.1080p.BluRay.x264.AAC5.1-[YTS.MX].mp4",
                                   2200000000), (Kind.VIDEO, None))

    def test_system(self):
        for name in (".DS_Store", "Thumbs.db", "thumbs.db", "desktop.ini", "Desktop.ini",
                     "._Movie.mkv", ".localized", "Icon\r"):
            self.assertEqual(self.kind(name), (Kind.SYSTEM, None), repr(name))

    def test_other_kinds(self):
        self.assertEqual(self.kind("notes.txt"), (Kind.OTHER, None))
        self.assertEqual(self.kind("How to play HEVC (THIS FILE).txt"), (Kind.OTHER, None))
        self.assertEqual(self.kind("Obsession 2026"), (Kind.OTHER, None))
        self.assertEqual(self.kind("Movie (2000) 1080p.mkv", 2 * 10 ** 9), (Kind.VIDEO, None))
        self.assertEqual(self.kind("Movie.ISO", 4 * 10 ** 9), (Kind.VIDEO, None))
        self.assertEqual(self.kind("Subtitles.rar"), (Kind.ARCHIVE, None))
        self.assertEqual(self.kind("movie.idx"), (Kind.SUBTITLE, None))
        self.assertEqual(self.kind(".srt"), (Kind.SUBTITLE, None))
        self.assertEqual(self.kind("Movie.Screenshot (1).png"), (Kind.ARTWORK, None))
        self.assertEqual(self.kind("Example.Movie.1998.1080p.BluRay.x264.AAC5.1-[YTS.MX]-poster.jpg"),
                         (Kind.ARTWORK, None))
        self.assertEqual(self.kind("Some Folder/Movie.mkv", 10 ** 9), (Kind.VIDEO, None))


class ArtTypeTests(unittest.TestCase):
    def test_tmm_names(self):
        stem = "Kung Fu Panda (2008) 720p"
        cases = {
            f"{stem}-poster.jpg": "poster", f"{stem}-fanart.jpg": "fanart",
            f"{stem}-banner.jpg": "banner", f"{stem}-clearart.png": "clearart",
            f"{stem}-clearlogo.png": "clearlogo", f"{stem}-discart.png": "discart",
            f"{stem}-keyart.jpg": "keyart", f"{stem}-landscape.jpg": "landscape",
            f"{stem}-thumb.jpg": "thumb", f"{stem}-logo.png": "clearlogo",
            f"{stem}-disc.png": "discart", f"{stem}-cdart.png": "discart",
            f"{stem}-cover.jpg": "poster", f"{stem}-fanart1.jpg": "fanart",
            "X-Men-poster.jpg": "poster", "ETRG-poster.jpg": "poster",
            "Movie-POSTER.JPG": "poster",
        }
        for name, expected in cases.items():
            self.assertEqual(art_type(name), expected, name)

    def test_set_art(self):
        self.assertEqual(art_type("movieset-poster.jpg"), "movieset-poster")
        self.assertEqual(art_type("movieset-fanart.jpg"), "movieset-fanart")
        self.assertEqual(art_type("Movieset-Poster.png"), "movieset-poster")

    def test_plain_names(self):
        cases = {
            "poster.jpg": "poster", "folder.jpg": "poster", "cover.jpg": "poster",
            "default.jpg": "poster", "movie.jpg": "poster", "Poster.bmp": "poster",
            "fanart.jpg": "fanart", "background.jpg": "fanart", "backdrop.jpg": "fanart",
            "art.jpg": "fanart", "banner.jpg": "banner", "clearart.png": "clearart",
            "clearlogo.png": "clearlogo", "logo.png": "clearlogo", "discart.png": "discart",
            "disc.png": "discart", "cdart.png": "discart", "landscape.jpg": "landscape",
            "keyart.jpg": "keyart", "thumb.jpg": "thumb", "fanart2.jpg": "fanart",
        }
        for name, expected in cases.items():
            self.assertEqual(art_type(name), expected, name)

    def test_unknown(self):
        for name in ("www.YTS.MX.jpg", "WWW.YIFY-TORRENTS.COM.jpg", "Spider-Man.jpg",
                     "Movie.Screenshot (1).png", "poster.txt", "poster", "Source (1).png",
                     "-poster.jpg"):
            self.assertIsNone(art_type(name), name)


class SubtitleInfoTests(unittest.TestCase):
    def test_spec_examples(self):
        self.assertEqual(subtitle_info("Movie.en.srt"), ("en", []))
        self.assertEqual(subtitle_info("Movie.eng.forced.srt"), ("en", ["forced"]))
        self.assertEqual(subtitle_info("Movie.English.srt"), ("en", []))
        self.assertEqual(subtitle_info("Movie.en.sdh.srt"), ("en", ["sdh"]))

    def test_real_patterns(self):
        cases = {
            "Movie (2014) 1080p.eng.srt": ("en", []),
            "Movie (2014) 1080p.fra.srt": ("fr", []),
            "Movie (2014) 1080p.fre.srt": ("fr", []),
            "Movie (2014) 1080p.deu.srt": ("de", []),
            "Movie (2014) 1080p.ger.srt": ("de", []),
            "Movie (2014) 1080p.chi.srt": ("zh", []),
            "Movie (2014) 1080p.zho.srt": ("zh", []),
            "Movie (2014) 1080p.kor.smi": ("ko", []),
            "Movie (2014) 1080p.sdh.srt": (None, ["sdh"]),
            "Movie (2014) 1080p.eng.sdh.srt": ("en", ["sdh"]),
            "Movie (2014) 1080p.hin.sdh.srt": ("hi", ["sdh"]),
            "Movie.eng.HI.srt": ("en", ["sdh"]),
            "Denmark (SDH).dan.HI.srt": ("da", ["sdh"]),
            "SDH.fre.HI.srt": ("fr", ["sdh"]),
            "SDH.eng.srt": ("en", ["sdh"]),
            "English (SDH).eng.HI.srt": ("en", ["sdh"]),
            "English.srt": ("en", []),
            "dut.srt": ("nl", []),
            "Español.spa.srt": ("es", []),
            "中文（简体）.chi.srt": ("zh", []),
            "Anger.Management.2003.1080p.BluRay.x264.AC3-ETRG.English.srt": ("en", []),
            "Movie.pt-BR.srt": ("pt", []),
            "Movie.en.forced.srt": ("en", ["forced"]),
            "Movie.forced.en.srt": ("en", ["forced"]),
            "Movie.eng.cc.srt": ("en", ["cc"]),
            "Movie.en.default.srt": ("en", []),
            "Movie.hi.srt": ("hi", []),
            "Movie.hi.sdh.srt": ("hi", ["sdh"]),
            "Movie.en.hi.srt": ("en", ["sdh"]),
        }
        for name, expected in cases.items():
            self.assertEqual(subtitle_info(name), expected, name)

    def test_tidy_names_read_back(self):
        """Names in the form organize writes (<name>.<lang>[.forced|.sdh].<ext>) round-trip."""
        for lang in ("en", "fr", "de", "hi", "zh", "pt"):
            for flags in ([], ["forced"], ["sdh"]):
                name = ".".join(["Kung Fu Panda (2008)", lang] + flags + ["srt"])
                self.assertEqual(subtitle_info(name), (lang, flags), name)

    def test_no_language(self):
        for name in ("Movie (2010) 1080p.srt", "Movie.2010.1080p.x264-YIFY.srt",
                     "3.Ninjas.1992.1080p.BluRay.x264.AAC-[YTS.MX].srt",
                     "21 & Over (2013).11592.srt", ".srt", ""):
            self.assertEqual(subtitle_info(name), (None, []), name)


class RealListingTests(unittest.TestCase):
    """Runs the parser over the shape of the real library (read from the private listing)."""

    TAG_PATTERNS = (
        re.compile(r"(?i)(?<![a-z0-9])(?:1080p|720p|2160p|4k|bluray|webrip|x264|x265|yts|aac"
                   r"|10bit)(?![a-z0-9])"),
        re.compile(r"(?<![A-Za-z])WEB(?![A-Za-z])"),  # "Dark Web" / "Charlotte's Web" are titles
        re.compile(r"(?<![0-9.])5\.1(?![0-9])"),
        re.compile(r"[\[\]]"),
    )

    @classmethod
    def setUpClass(cls):
        if not os.path.exists(REAL_LISTING):
            raise unittest.SkipTest("private real listing not present")
        cls.rows = load_listing_rows()
        cls.top_names = sorted({r.split("/")[0] for r, _ in cls.rows if "/" in r})

    def test_top_level_folder_names(self):
        parsed = {name: parse_name(name) for name in self.top_names}
        with_year = [n for n in self.top_names if re.search(r"\((\d{4})\)", n)]
        hits = [n for n in with_year
                if parsed[n].year == int(re.search(r"\((\d{4})\)", n).group(1))]
        self.assertGreaterEqual(len(hits) / max(1, len(with_year)), 0.97)
        for name, p in parsed.items():
            for pattern in self.TAG_PATTERNS:
                self.assertIsNone(pattern.search(p.title), f"{name!r} -> {p.title!r}")
            self.assertTrue(p.title, name)
        conf = collections.Counter(p.confidence for p in parsed.values())
        editions = collections.Counter(p.edition for p in parsed.values() if p.edition)
        low = [n for n, p in parsed.items() if p.confidence == "low"]
        print(f"\n[names] {len(self.top_names)} top-level folders: high={conf['high']} "
              f"medium={conf['medium']} low={conf['low']}; '(YYYY)' year found "
              f"{len(hits)}/{len(with_year)}")
        print(f"[names] with edition: {sum(editions.values())} {dict(sorted(editions.items()))}")
        print(f"[names] low-confidence names (first 40 of {len(low)}):")
        for name in low[:40]:
            print(f"    {name!r} -> {parsed[name].title!r}")

    def test_video_file_names_agree_with_folders(self):
        checked = agree = 0
        for relpath, size in self.rows:
            parts = relpath.split("/")
            if len(parts) < 2 or parts[0] in (".deletedByTMM", "Pending Files"):
                continue
            kind, _ = classify_file(parts[-1], size, "/".join(parts[1:-1]) or None)
            if kind != Kind.VIDEO:
                continue
            folder, video = parse_name(parts[-2]), parse_name(parts[-1], is_file=True)
            if folder.year and video.year:
                checked += 1
                agree += folder.year == video.year
        print(f"\n[names] main videos with a year in both folder and file name: {checked}, "
              f"same year: {agree}")
        self.assertGreater(checked, 1000)
        self.assertGreaterEqual(agree / checked, 0.98)

    def test_every_file_classifies(self):
        kinds = collections.Counter()
        arts = collections.Counter()
        for relpath, size in self.rows:
            if relpath.endswith("/"):
                continue
            parts = relpath.split("/")
            kind, extra = classify_file(parts[-1], size, "/".join(parts[1:-1]) or None)
            kinds[kind] += 1
            parse_name(parts[-1], is_file=True)
            if kind == Kind.ARTWORK:
                arts[art_type(parts[-1])] += 1
            if kind == Kind.SUBTITLE:
                lang, flags = subtitle_info(parts[-1])
                self.assertTrue(lang is None or len(lang) in (2, 3))
            if parts[-1].lower().startswith("www.yts.") and not parts[-1].endswith(".part"):
                self.assertEqual(kind, Kind.JUNK, relpath)
            if re.search(r"-(poster|fanart|clearlogo|banner)\.(jpg|png)$", parts[-1]):
                self.assertEqual(kind, Kind.ARTWORK, relpath)
        print(f"\n[names] file kinds: {dict(sorted(kinds.items()))}")
        print(f"[names] art types: {dict(sorted(arts.items(), key=lambda kv: str(kv[0])))}")
        self.assertGreater(kinds[Kind.VIDEO], 1500)
        self.assertGreater(kinds[Kind.JUNK], 1000)


if __name__ == "__main__":
    unittest.main()
