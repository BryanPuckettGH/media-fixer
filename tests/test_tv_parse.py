"""Tests for plexfixer.tv.parse (episode markers, season folders, show folders)."""
import unittest

from plexfixer.tv import parse as P


def ep(name, season_known=False):
    e = P.parse_episode_name(name, season_known=season_known)
    m = e.marker
    return (m.form if m else None, m.season if m else None, m.episodes if m else None,
            m.air_date if m else None, e.show_title, e.show_year, e.title, e.part)


class EpisodeMarkers(unittest.TestCase):
    CASES = [
        ("Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.mkv",
         ("sxxexx", 1, [1], None, "Breaking Bad", None, "Pilot", None)),
        ("breaking.bad.s1e2.hdtv.mkv", ("sxxexx", 1, [2], None, "Breaking Bad", None, None, None)),
        ("Show - S01E01-E02 - Title.mkv", ("sxxexx", 1, [1, 2], None, "Show", None, "Title", None)),
        ("Show.S01E01E02.mkv", ("sxxexx", 1, [1, 2], None, "Show", None, None, None)),
        ("Show.Name.S01E05-07.mkv", ("sxxexx", 1, [5, 6, 7], None, "Show Name", None, None, None)),
        ("Show - s02e18-e19 - Title.mkv", ("sxxexx", 2, [18, 19], None, "Show", None, "Title", None)),
        ("Show 1x02 Title.avi", ("nxnn", 1, [2], None, "Show", None, "Title", None)),
        ("Show.1x02-03.avi", ("nxnn", 1, [2, 3], None, "Show", None, None, None)),
        ("S01 E02 - Pilot.mkv", ("sxxexx", 1, [2], None, None, None, "Pilot", None)),
        ("Show - Season 1 Episode 2 - Title.mkv", ("words", 1, [2], None, "Show", None, "Title", None)),
        ("Show S00E01 Special.mkv", ("sxxexx", 0, [1], None, "Show", None, "Special", None)),
        ("Show.2024.03.15.Guest.Name.720p.WEB.h264.mkv",
         ("date", None, [], "2024-03-15", "Show", None, "Guest Name", None)),
        ("Show - 2024-03-15.mkv", ("date", None, [], "2024-03-15", "Show", None, None, None)),
        ("Show - 15-03-2024 - Title.mkv", ("date", None, [], "2024-03-15", "Show", None, "Title", None)),
        ("The Colbert Report (2005) - 2011-11-15 - Elijah Wood.avi",
         ("date", None, [], "2011-11-15", "The Colbert Report", 2005, "Elijah Wood", None)),
        ("Doctor Who (1963) - s01e01 - An Unearthly Child (1).mp4",
         ("sxxexx", 1, [1], None, "Doctor Who", 1963, "An Unearthly Child (1)", None)),
        ("Grey's Anatomy (2005) - s01e01 - pt1.avi",
         ("sxxexx", 1, [1], None, "Grey's Anatomy", 2005, None, 1)),
        ("Show - s01e01 - Title - pt2.mkv", ("sxxexx", 1, [1], None, "Show", None, "Title", 2)),
        ("Show - s01e01 - The Best of Both Worlds, Part 1.mkv",
         ("sxxexx", 1, [1], None, "Show", None, "The Best of Both Worlds, Part 1", None)),
        ("The.Office.US.S02E01.The.Dundies.720p.WEB-DL.mkv",
         ("sxxexx", 2, [1], None, "The Office US", None, "The Dundies", None)),
        ("Doctor.Who.2005.S01E01.Rose.mkv", ("sxxexx", 1, [1], None, "Doctor Who", 2005, "Rose", None)),
        ("Marvels.Agents.of.S.H.I.E.L.D.S01E01.Pilot.mkv",
         ("sxxexx", 1, [1], None, "Marvels Agents of S.H.I.E.L.D", None, "Pilot", None)),
        ("Show - s01e05 - 7 Days.mkv", ("sxxexx", 1, [5], None, "Show", None, "7 Days", None)),
        ("Show - s01e01 - 1969.mkv", ("sxxexx", 1, [1], None, "Show", None, "1969", None)),
        ("Band of Brothers (2001) - s01e01 - Currahee [1080p Bluray].mkv",
         ("sxxexx", 1, [1], None, "Band of Brothers", 2001, "Currahee", None)),
        ("[SubGroup] Show.Name.S03E10.1080p.mkv", ("sxxexx", 3, [10], None, "Show Name", None, None, None)),
        ("show_name_s02e03_title_here.mkv", ("sxxexx", 2, [3], None, "Show Name", None, "Title Here", None)),
        ("1923 (2022) - s01e01 - 1923.mkv", ("sxxexx", 1, [1], None, "1923", 2022, "1923", None)),
        ("Show (2010) - s2011e05.mkv", ("sxxexx", 2011, [5], None, "Show", 2010, None, None)),
    ]

    def test_real_world_names(self):
        for name, want in self.CASES:
            with self.subTest(name=name):
                self.assertEqual(ep(name), want)

    def test_not_episodes(self):
        for name in ("1920x1080 sample.mkv", "Show.x264.mkv", "Some Movie (2010) 1080p.mkv",
                     "Episode 02.mkv", "02 - Pilot.mkv"):
            with self.subTest(name=name):
                self.assertIsNone(P.parse_episode_name(name).marker)

    def test_episode_only_needs_a_known_season(self):
        self.assertEqual(ep("Episode 02.mkv", season_known=True)[:3], ("episode", None, [2]))
        self.assertEqual(ep("E05 - Title.mkv", season_known=True)[:3], ("episode", None, [5]))
        bare = P.parse_episode_name("02 - Pilot.mkv", season_known=True)
        self.assertEqual((bare.marker.form, bare.marker.episodes, bare.title), ("bare", [2], "Pilot"))

    def test_invalid_dates_are_not_dates(self):
        self.assertIsNone(P.parse_episode_name("Show 2024.13.45.mkv").marker)

    def test_own_tags_and_clash_numbers(self):
        e = P.parse_episode_name("Show (2008) - s01e01 - Pilot [1080p].mkv")
        self.assertEqual((e.title, e.own_tag), ("Pilot", "1080p"))
        e = P.parse_episode_name("Show - s01e01 (2) [4K HDR].mkv")
        self.assertEqual((e.title, e.own_tag), (None, "4K HDR"))
        e = P.parse_episode_name("Show - s01e01 - Pilot (2) [720p].mkv")
        self.assertEqual(e.title, "Pilot (2)")


class Folders(unittest.TestCase):
    def test_season_folders(self):
        cases = {"Season 1": 1, "Season 01": 1, "season 10": 10, "S01": 1, "s2": 2, "Series 2": 2,
                 "Specials": 0, "Special": 0, "Season 00": 0, "Season 1 (2008)": 1,
                 "Season 2011": 2011, "Staffel 3": 3, "Breaking Bad": None, "Subs": None,
                 "Season": None}
        for name, want in cases.items():
            with self.subTest(name=name):
                self.assertEqual(P.season_folder_number(name), want)

    def test_show_folders(self):
        cases = {
            "Breaking Bad": ("Breaking Bad", None, {}, None, False),
            "Bluey (2018) {tvdb-353546}": ("Bluey", 2018, {"tvdb": "353546"}, None, False),
            "The Office (US) (2005) {tmdb-2316}": ("The Office (US)", 2005, {"tmdb": "2316"}, None, False),
            "Breaking.Bad.S02.1080p.BluRay.x264-GRP": ("Breaking Bad", None, {}, 2, True),
            "The.Wire.S01-S05.COMPLETE.720p": ("The Wire", None, {}, None, True),
            "Breaking Bad Season 2": ("Breaking Bad", None, {}, 2, True),
            "Show.S01E01.720p.HDTV-GRP": ("Show", None, {}, 1, True),
            "Doctor.Who.2005.S01.1080p": ("Doctor Who", 2005, {}, 1, True),
            "The Wire Complete Series": ("The Wire", None, {}, None, True),
        }
        for name, want in cases.items():
            with self.subTest(name=name):
                f = P.parse_show_folder(name)
                self.assertEqual((f.title, f.year, f.ids, f.season, f.is_pack), want)

    def test_subs_folder(self):
        self.assertTrue(P.is_subs_folder("Subs"))
        self.assertTrue(P.is_subs_folder("subtitles"))
        self.assertFalse(P.is_subs_folder("Season 1"))


class Names(unittest.TestCase):
    def test_marker_text(self):
        self.assertEqual(P.marker_text(1, [1], None), "s01e01")
        self.assertEqual(P.marker_text(2, [18, 19], None), "s02e18-e19")
        self.assertEqual(P.marker_text(0, [13], None), "s00e13")
        self.assertEqual(P.marker_text(2011, [], "2011-11-15"), "2011-11-15")

    def test_episode_stem(self):
        self.assertEqual(P.episode_stem("Show (2008)", 1, [1], None, "Pilot", None, "1080p"),
                         "Show (2008) - s01e01 - Pilot [1080p]")
        self.assertEqual(P.episode_stem("Show", 1, [1, 2], None, None, 1, None, clash=2),
                         "Show - s01e01-e02 (2) - pt1")
        self.assertEqual(P.episode_stem("Show", 2, [17], None, "Title", 1, "1080p"),
                         "Show - s02e17 - Title [1080p] - pt1")

    def test_round_trip(self):
        """Parsing a name Plex Fixer wrote gives back the same pieces (no renaming loops)."""
        samples = [
            ("Breaking Bad", 2008, 1, [1], None, "Pilot", None, "1080p"),
            ("Breaking Bad", 2008, 1, [2, 3], None, "Cat's in the Bag", None, None),
            ("Doctor Who", 1963, 1, [1], None, "An Unearthly Child (1)", None, None),
            ("Grey's Anatomy", 2005, 1, [1], None, None, 1, None),
            ("Grey's Anatomy", 2005, 0, [1], None, "Straight to the Heart", None, "SD"),
            ("The Colbert Report", 2005, 8, [], "2011-11-15", "Elijah Wood", None, "720p"),
            ("Show", None, 1, [1], None, "Who Are You - Part 1", None, "4K HDR"),
            ("Show", None, 1, [1], None, None, None, "720p"),
            ("Show", None, 3, [9], None, "Title", 2, None),
            ("Grey's Anatomy", 2005, 1, [1], None, None, 1, "SD"),
            ("Show", 2001, 2, [17], None, "Title", 3, "1080p HDR"),
        ]
        for title, year, season, eps, date, ep_title, part, tag in samples:
            for clash in (1, 2):
                stem = P.episode_stem(P.show_label(title, year), season, eps, date, ep_title, part,
                                      tag, clash=clash)
                with self.subTest(stem=stem):
                    e = P.parse_episode_name(stem + ".mkv", season_known=True)
                    self.assertEqual(e.show_title, title)
                    self.assertEqual(e.show_year, year)
                    if date:
                        self.assertEqual(e.marker.air_date, date)
                    else:
                        self.assertEqual((e.marker.season, e.marker.episodes), (season, eps))
                    want_title = ep_title
                    if clash > 1 and ep_title is not None:
                        want_title = "{} ({})".format(ep_title, clash)
                    self.assertEqual(e.title, want_title)
                    self.assertEqual(e.part, part)
                    self.assertEqual(e.own_tag, tag)

    def test_same_show(self):
        self.assertTrue(P.same_show("the office us", "the office us"))
        self.assertTrue(P.same_show("doctor who", "doctor who"))
        self.assertTrue(P.same_show("marvels agents of shield", "marvels agents of s h i e l d"))
        self.assertFalse(P.same_show("misc", "breaking bad"))
        self.assertFalse(P.same_show("kids", "bluey"))


if __name__ == "__main__":
    unittest.main()


class MessyNames(unittest.TestCase):
    """Regressions from the test-rig's messy TV library."""

    def test_leading_episode_number_is_not_the_show(self):
        e = P.parse_episode_name("03 - Breaking.Bad.S01E03.And.the.Bags.in.the.River.mkv")
        self.assertEqual((e.show_title, e.title, e.season, e.episodes),
                         ("Breaking Bad", "And the Bags in the River", 1, [3]))
        for name, show in (("30 Rock S01E05.mkv", "30 Rock"), ("30.Rock.S01E30.mkv", "30 Rock"),
                           ("24.S01E24.mkv", "24"), ("9-1-1.S01E01.mkv", "9-1-1"),
                           ("1923 - s01e01.mkv", "1923"), ("24 - S01E24 - Title.mkv", "24")):
            with self.subTest(name=name):
                self.assertEqual(P.parse_episode_name(name).show_title, show)

    def test_air_date_folder_gives_no_year(self):
        f = P.parse_show_folder("The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]")
        self.assertEqual((f.title, f.year, f.is_pack), ("The Daily Show", None, True))
        self.assertIsNotNone(P.is_episode_folder("The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]"))

    def test_episode_release_folders(self):
        m = P.is_episode_folder("Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS")
        self.assertEqual((m.season, m.episodes), (1, [5]))
        for name in ("Severance (2022) Season 1 [2160p]", "Breaking.Bad.S02.1080p", "Breaking Bad",
                     "Season 1"):
            with self.subTest(name=name):
                self.assertIsNone(P.is_episode_folder(name))
