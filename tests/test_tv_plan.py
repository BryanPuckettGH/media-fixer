"""Tests for plexfixer.tv scan + plan (on a saved-listing view; nothing touches a disk)."""
import unittest

from plexfixer.fsview import ListingFS
from plexfixer.models import ProbeInfo, Settings
from plexfixer.tv import plan as plan_mod
from plexfixer.tv import scan as scan_mod

MB = 1_000_000


def make_plan(rows, opts=None, probes=None, settings=None, contents=None):
    fs = ListingFS([(rel, size, 1_700_000_000.0) for rel, size in rows], root="/lib/TV",
                   contents=contents)
    settings = settings or Settings()
    result = scan_mod.walk(fs, settings)
    result.root = "/lib/TV"
    scan_mod.find_episodes(result, fs)
    for ep in result.episodes:
        if probes and ep.id in probes:
            ep.probe = probes[ep.id]
    return plan_mod.build_plan(result, settings, opts or plan_mod.TvOptions(probe=bool(probes)),
                               "/lib/_Plex Fixer Holding", "2026-11-26T20:00:00-05:00")


def moves(plan):
    return {o["src"]: o["dst"] for o in plan["operations"] if o["op"] == "move"}


def holds(plan):
    return {o["src"]: o for o in plan["operations"] if o["op"] == "to_holding"}


def probe(tier, size_label=None, duration=1800.0, ok=True, bit_rate=5_000_000, hdr=None):
    labels = {2160: "4K", 1080: "1080p", 720: "720p", 480: "480p", 360: "360p"}
    width = {2160: 3840, 1080: 1920, 720: 1280, 480: 854, 360: 640}.get(tier, 0)
    return ProbeInfo(ok=ok, width=width, height=tier, duration_s=duration, tier=tier,
                     tier_label=labels.get(tier, "unknown"), bit_rate=bit_rate, hdr=hdr)


class Layout(unittest.TestCase):
    def test_plex_layout(self):
        plan = make_plan([
            ("Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.mkv", 300 * MB),
            ("Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.eng.srt", 50_000),
            ("Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.forced.en.srt", 5_000),
            ("Breaking.Bad.S02.1080p.BluRay.x264-GRP/Breaking.Bad.S02E01-E02.1080p.mkv", 900 * MB),
            ("Breaking.Bad.S02.1080p.BluRay.x264-GRP/Sample/sample.mkv", 5 * MB),
            ("Doctor Who (2005) {tvdb-78804}/Specials/Doctor.Who.2005.S00E01.The.Christmas.Invasion.mkv", 400 * MB),
            ("The Colbert Report (2005)/Season 08/The.Colbert.Report.2011.11.15.Elijah.Wood.mkv", 200 * MB),
            ("The.Daily.Show.2024.03.15.Guest.mkv", 200 * MB),
            ("Loose.Show.S03E04.Title.Here.mkv", 300 * MB),
            ("Some Movie (2010).mkv", 900 * MB),
        ], opts=plan_mod.TvOptions(probe=False))
        m = moves(plan)
        self.assertEqual(m["Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.mkv"],
                         "Breaking Bad/Season 01/Breaking Bad - s01e01 - Pilot.mkv")
        self.assertEqual(m["Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.eng.srt"],
                         "Breaking Bad/Season 01/Breaking Bad - s01e01 - Pilot.en.srt")
        self.assertEqual(m["Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.forced.en.srt"],
                         "Breaking Bad/Season 01/Breaking Bad - s01e01 - Pilot.en.forced.srt")
        self.assertEqual(m["Breaking.Bad.S02.1080p.BluRay.x264-GRP/Breaking.Bad.S02E01-E02.1080p.mkv"],
                         "Breaking Bad/Season 02/Breaking Bad - s02e01-e02.mkv")
        self.assertEqual(m["Doctor Who (2005) {tvdb-78804}/Specials/Doctor.Who.2005.S00E01.The.Christmas.Invasion.mkv"],
                         "Doctor Who (2005) {tvdb-78804}/Season 00/Doctor Who (2005) - s00e01 - The Christmas Invasion.mkv")
        self.assertEqual(m["The Colbert Report (2005)/Season 08/The.Colbert.Report.2011.11.15.Elijah.Wood.mkv"],
                         "The Colbert Report (2005)/Season 08/The Colbert Report (2005) - 2011-11-15 - Elijah Wood.mkv")
        self.assertEqual(m["The.Daily.Show.2024.03.15.Guest.mkv"],
                         "The Daily Show/Season 2024/The Daily Show - 2024-03-15 - Guest.mkv")
        self.assertEqual(m["Loose.Show.S03E04.Title.Here.mkv"],
                         "Loose Show/Season 03/Loose Show - s03e04 - Title Here.mkv")
        self.assertIn("Breaking.Bad.S02.1080p.BluRay.x264-GRP/Sample/sample.mkv", holds(plan))
        self.assertEqual([r["relpath"] for r in plan["not_episodes"]], ["Some Movie (2010).mkv"])
        rm = [o["src"] for o in plan["operations"] if o["op"] == "rmdir_if_empty"]
        self.assertIn("Breaking Bad/Season 1", rm)
        self.assertIn("Breaking.Bad.S02.1080p.BluRay.x264-GRP", rm)
        self.assertNotIn("Breaking Bad", rm)
        tv = plan["shows"]
        self.assertEqual(sorted(s["title"] for s in tv),
                         ["Breaking Bad", "Doctor Who", "Loose Show", "The Colbert Report",
                          "The Daily Show"])
        dw = next(s for s in tv if s["title"] == "Doctor Who")
        self.assertEqual((dw["year"], dw["tvdb_id"], dw["target_folder"]),
                         (2005, 78804, "Doctor Who (2005) {tvdb-78804}"))

    def test_contract_keys(self):
        plan = make_plan([("Show/Season 1/Show.S01E01.mkv", 100 * MB)])
        for key in ("kind", "version", "root", "created_at", "holding_dir", "settings", "shows",
                    "duplicates", "operations", "not_episodes", "junk", "summary"):
            self.assertIn(key, plan)
        show = plan["shows"][0]
        for key in ("id", "title", "year", "tvmaze_id", "tvdb_id", "current_folders",
                    "target_folder", "seasons"):
            self.assertIn(key, show)
        row = show["seasons"][0]["episodes"][0]
        for key in ("id", "season", "episodes", "title", "current", "target", "tier_label",
                    "width", "height", "size_bytes", "action", "reason"):
            self.assertIn(key, row)
        for op in plan["operations"]:
            for key in ("op", "src", "dst", "reason", "unit_id", "size_bytes", "status", "category"):
                self.assertIn(key, op)

    def test_no_titles_and_no_tags(self):
        plan = make_plan([("Show/Season 1/Show.S01E01.Pilot.1080p.mkv", 100 * MB)],
                         opts=plan_mod.TvOptions(probe=False, episode_titles=False,
                                                 quality_tags=False))
        self.assertEqual(moves(plan)["Show/Season 1/Show.S01E01.Pilot.1080p.mkv"],
                         "Show/Season 01/Show - s01e01.mkv")

    def test_already_tidy_plans_nothing(self):
        plan = make_plan([
            ("Show (2001)/Season 01/Show (2001) - s01e01 - Pilot.mkv", 100 * MB),
            ("Show (2001)/Season 01/Show (2001) - s01e01 - Pilot.en.srt", 10_000),
            ("Show (2001)/Season 00/Show (2001) - s00e01.mkv", 100 * MB),
            ("Show (2001)/poster.jpg", 1000),
            ("Show (2001)/Season 01/Season01.jpg", 1000),
        ])
        self.assertEqual(plan["operations"], [])

    def test_yearless_files_join_the_show_with_a_year(self):
        plan = make_plan([
            ("Doctor Who (2005)/Season 01/Doctor Who (2005) - s01e01.mkv", 100 * MB),
            ("Doctor.Who.S01E02.mkv", 100 * MB),
        ])
        self.assertEqual(len(plan["shows"]), 1)
        self.assertEqual(moves(plan)["Doctor.Who.S01E02.mkv"],
                         "Doctor Who (2005)/Season 01/Doctor Who (2005) - s01e02.mkv")

    def test_split_parts_are_not_duplicates(self):
        plan = make_plan([
            ("Grey's Anatomy (2005) - s01e01 - pt1.avi", 100 * MB),
            ("Grey's Anatomy (2005) - s01e01 - pt2.avi", 100 * MB),
        ])
        self.assertEqual(plan["duplicates"], [])
        self.assertEqual(sorted(moves(plan).values()), [
            "Grey's Anatomy (2005)/Season 01/Grey's Anatomy (2005) - s01e01 - pt1.avi",
            "Grey's Anatomy (2005)/Season 01/Grey's Anatomy (2005) - s01e01 - pt2.avi"])

    def test_specials_folder_is_season_zero_not_extras(self):
        plan = make_plan([("Show/Specials/Episode 3.mkv", 100 * MB),
                          ("Show/Featurettes/Making Of.mkv", 100 * MB),
                          ("Show/Season 1/Show - s01e01 - Pilot-trailer.mkv", 10 * MB)])
        self.assertEqual(moves(plan), {"Show/Specials/Episode 3.mkv": "Show/Season 00/Show - s00e03.mkv"})
        reasons = {r["relpath"]: r["reason"] for r in plan["not_episodes"]}
        self.assertIn("Show/Featurettes/Making Of.mkv", reasons)
        self.assertIn("Show/Season 1/Show - s01e01 - Pilot-trailer.mkv", reasons)

    def test_show_folder_rename_moves_the_rest_along(self):
        plan = make_plan([
            ("Bluey {tvdb-353546}/Season 1/Bluey.S01E01.mkv", 100 * MB),
            ("Bluey {tvdb-353546}/folder.jpg", 1000),
            ("Bluey {tvdb-353546}/tvshow.nfo", 1000),
            ("Bluey {tvdb-353546}/Season 1/Season01.jpg", 1000),
        ])
        m = moves(plan)                  # no year known: the folder name stays, the nfo stays
        self.assertEqual(m, {"Bluey {tvdb-353546}/Season 1/Bluey.S01E01.mkv":
                             "Bluey {tvdb-353546}/Season 01/Bluey - s01e01.mkv",
                             "Bluey {tvdb-353546}/Season 1/Season01.jpg":
                             "Bluey {tvdb-353546}/Season 01/Season01.jpg",
                             "Bluey {tvdb-353546}/folder.jpg": "Bluey {tvdb-353546}/poster.jpg"})
        plan = make_plan([
            ("Bluey/Season 1/Bluey (2018) - S01E01.mkv", 100 * MB),
            ("Bluey/folder.jpg", 1000),
            ("Bluey/tvshow.nfo", 1000),
            ("Bluey/Season 1/Season01.jpg", 1000),
        ])
        m = moves(plan)
        self.assertEqual(m["Bluey/folder.jpg"], "Bluey (2018)/poster.jpg")
        self.assertEqual(m["Bluey/tvshow.nfo"], "Bluey (2018)/tvshow.nfo")
        self.assertEqual(m["Bluey/Season 1/Season01.jpg"], "Bluey (2018)/Season 01/Season01.jpg")
        self.assertEqual(m["Bluey/Season 1/Bluey (2018) - S01E01.mkv"],
                         "Bluey (2018)/Season 01/Bluey (2018) - s01e01.mkv")

    def test_unsure_moves_need_a_look(self):
        plan = make_plan([("Kids/Bluey/Season 1/Bluey.S01E01.mkv", 100 * MB),
                          ("Bluey/Season 2/02 - Title.mkv", 100 * MB)])
        status = {o["src"]: o["status"] for o in plan["operations"] if o["op"] == "move"}
        self.assertEqual(status["Kids/Bluey/Season 1/Bluey.S01E01.mkv"], "review")
        self.assertEqual(status["Bluey/Season 2/02 - Title.mkv"], "review")

    def test_name_clash_gets_a_number(self):
        plan = make_plan([
            ("Show/Show - s01e01.mkv", 100 * MB),
            ("Show/Season 01/Show - s01e01.mkv", 50 * MB),   # a different file already there
        ], probes={"Show/Show - s01e01.mkv": probe(1080, duration=1800),
                   "Show/Season 01/Show - s01e01.mkv": probe(1080, duration=600)})
        # same episode twice, lengths differ a lot: a duplicate that needs a look
        dup = plan["duplicates"][0]
        self.assertEqual(dup["status"], "review")


NFO = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<tvshow>\n'
       b'  <title>Breaking Bad</title>\n  <year>2008</year>\n'
       b'  <uniqueid default="true" type="tvdb">81189</uniqueid>\n'
       b'  <uniqueid default="false" type="imdb">tt0903747</uniqueid>\n'
       b'  <uniqueid default="false" type="tmdb">1396</uniqueid>\n</tvshow>\n')


class MessyLibrary(unittest.TestCase):
    """Regressions from the test-rig's messy TV library (MacApp/TestRig/make_messy_library.sh)."""

    def test_leading_number_in_a_season_folder(self):
        plan = make_plan([("Breaking Bad/Season 1/03 - Breaking.Bad.S01E03.And.the.Bags.in.the.River.mkv",
                           64 * MB)])
        op = next(o for o in plan["operations"] if o["op"] == "move")
        self.assertEqual(op["dst"], "Breaking Bad/Season 01/Breaking Bad - s01e03 - And the Bags in the River.mkv")
        self.assertEqual(op["status"], "auto")
        self.assertEqual([s["title"] for s in plan["shows"]], ["Breaking Bad"])

    def test_daily_show_never_takes_the_air_date_year(self):
        plan = make_plan([
            ("The Daily Show/The.Daily.Show.2024.03.18.Jon.Stewart.720p.WEB.h264-EDITH.mkv", 60 * MB),
            ("The Daily Show/The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]/"
             "The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH.mkv", 90 * MB),
            ("The Daily Show/The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]/RARBG_DO_NOT_MIRROR.exe", 141),
            ("The.Daily.Show.2024.03.15.mkv", 60 * MB),
        ])
        self.assertEqual([(s["title"], s["year"]) for s in plan["shows"]], [("The Daily Show", None)])
        m = moves(plan)
        self.assertEqual(m["The.Daily.Show.2024.03.15.mkv"],
                         "The Daily Show/Season 2024/The Daily Show - 2024-03-15.mkv")
        self.assertEqual(m["The Daily Show/The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]/"
                           "The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH.mkv"],
                         "The Daily Show/Season 2024/The Daily Show - 2024-03-19.mkv")
        self.assertTrue(all(o["status"] == "auto" for o in plan["operations"]))
        rm = [o["src"] for o in plan["operations"] if o["op"] == "rmdir_if_empty"]
        self.assertIn("The Daily Show/The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]", rm)

    def test_episode_in_its_own_release_folder(self):
        w = "Breaking Bad/Season 1/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS"
        plan = make_plan([
            (w + "/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS.mkv", 100 * MB),
            (w + "/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS.nfo", 350),
            (w + "/RARBG.txt", 68),
            (w + "/Sample/breaking.bad.s01e05.1080p.bluray.x264-rovers.sample.mkv", 19341),
            (w + "/Subs/2_English.srt", 223),
        ])
        m = moves(plan)
        self.assertEqual(m[w + "/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS.mkv"],
                         "Breaking Bad/Season 01/Breaking Bad - s01e05 - Gray Matter.mkv")
        self.assertEqual(m[w + "/Subs/2_English.srt"],
                         "Breaking Bad/Season 01/Breaking Bad - s01e05 - Gray Matter.en.srt")
        self.assertTrue(all(o["status"] == "auto" for o in plan["operations"]))
        rm = [o["src"] for o in plan["operations"] if o["op"] == "rmdir_if_empty"]
        for d in (w + "/Subs", w + "/Sample", w, "Breaking Bad/Season 1"):
            self.assertIn(d, rm)
        unit = {o["src"]: o["unit_id"] for o in plan["operations"] if o["op"] == "move"}
        self.assertEqual(unit[w + "/Subs/2_English.srt"],
                         w + "/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS.mkv")

    def test_tvshow_nfo_gives_year_and_ids(self):
        rows = [("Breaking Bad/Season 1/Breaking Bad - S01E04 - Cancer Man.mkv", 60 * MB),
                ("Breaking Bad/tvshow.nfo", len(NFO)),
                ("Breaking Bad/poster.jpg", 651),
                ("Breaking Bad/El Camino - A Breaking Bad Movie (2019) 1080p.mkv", 90 * MB),
                ("Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv", 70 * MB)]
        plan = make_plan(rows, contents={"Breaking Bad/tvshow.nfo": NFO})
        show = plan["shows"][0]
        self.assertEqual((show["title"], show["year"], show["tvdb_id"], show["target_folder"]),
                         ("Breaking Bad", 2008, 81189, "Breaking Bad (2008)"))
        m = moves(plan)
        self.assertEqual(m["Breaking Bad/tvshow.nfo"], "Breaking Bad (2008)/tvshow.nfo")
        self.assertEqual(m["Breaking Bad/poster.jpg"], "Breaking Bad (2008)/poster.jpg")
        self.assertEqual(m["Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv"],
                         "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e01.mkv")
        self.assertNotIn("Breaking Bad/El Camino - A Breaking Bad Movie (2019) 1080p.mkv", m)
        self.assertEqual(len(plan["shows"]), 1)

    def test_nfo_parser(self):
        info = scan_mod.parse_tvshow_nfo(NFO)
        self.assertEqual(info, {"title": "Breaking Bad", "year": 2008,
                                "ids": {"tvdb": "81189", "imdb": "tt0903747", "tmdb": "1396"}})
        info = scan_mod.parse_tvshow_nfo(b"<tvshow><title>X</title><premiered>2019-04-01</premiered>"
                                         b"<tvdbid>123</tvdbid><imdb_id>tt42</imdb_id></tvshow>")
        self.assertEqual(info, {"title": "X", "year": 2019, "ids": {"tvdb": "123", "imdb": "tt42"}})
        self.assertEqual(scan_mod.parse_tvshow_nfo(b"<movie><title>X</title></movie>"), {})

    def test_quality_tag_only_after_a_good_check(self):
        rows = [("Severance (2022)/Season 01/Severance.S01E01.Good.News.About.Hell.2160p.mkv", 150 * MB),
                ("Severance (2022)/Season 01/Severance.S01E04.The.You.You.Are.2160p.mkv", 2 * MB)]
        probes = {rows[0][0]: probe(2160, hdr="HDR10"),
                  rows[1][0]: ProbeInfo(ok=False, error="no video stream")}
        m = moves(make_plan(rows, probes=probes))
        self.assertEqual(m[rows[0][0]], "Severance (2022)/Season 01/Severance (2022) - s01e01 - "
                                        "Good News About Hell [4K HDR].mkv")
        self.assertEqual(m[rows[1][0]], "Severance (2022)/Season 01/Severance (2022) - s01e04 - "
                                        "The You You Are.mkv")
        m = moves(make_plan(rows, opts=plan_mod.TvOptions(probe=False)))
        self.assertEqual(m[rows[0][0]], "Severance (2022)/Season 01/Severance (2022) - s01e01 - "
                                        "Good News About Hell.mkv")
        # a tag Plex Fixer wrote after a real check stays when the check is off
        kept = make_plan([("Show/Season 01/Show - s01e01 [4K].mkv", 100 * MB)],
                         opts=plan_mod.TvOptions(probe=False))
        self.assertEqual(kept["operations"], [])

    def test_season_art_and_empty_season_folders(self):
        plan = make_plan([
            ("Breaking Bad/Season 1/Breaking Bad - S01E04 - Cancer Man.mkv", 60 * MB),
            ("Breaking Bad/Season 1/folder.jpg", 661),
            ("Breaking Bad/Specials/Breaking.Bad.S00E01.Good.Cop.Bad.Cop.mkv", 39 * MB),
            ("Breaking Bad/season-specials-poster.jpg", 600),
            ("Breaking Bad/season02-poster.jpg", 600),
            ("Breaking Bad/Season 3/", -1),
            ("Breaking Bad/Season 01/Thumbs.db", 2048),
        ])
        m = moves(plan)
        self.assertEqual(m["Breaking Bad/Season 1/folder.jpg"], "Breaking Bad/Season 01/Season01.jpg")
        self.assertEqual(m["Breaking Bad/season-specials-poster.jpg"],
                         "Breaking Bad/Season 00/season-specials-poster.jpg")
        self.assertNotIn("Breaking Bad/season02-poster.jpg", m)     # no season 2 episodes
        rm = [o["src"] for o in plan["operations"] if o["op"] == "rmdir_if_empty"]
        self.assertIn("Breaking Bad/Season 1", rm)
        self.assertIn("Breaking Bad/Season 3", rm)
        self.assertIn("Breaking Bad/Specials", rm)
        self.assertNotIn("Breaking Bad/Season 01", rm)       # the target folder stays

    def test_folder_letter_case_is_fixed(self):
        plan = make_plan([("breaking bad/Season 01/Breaking Bad - s01e01.mkv", 60 * MB),
                          ("breaking bad/season 02/Breaking.Bad.S02E01.mkv", 60 * MB)])
        dir_ops = [(o["src"], o["dst"]) for o in plan["operations"] if o.get("kind") == "dir"]
        self.assertEqual(dir_ops, [("breaking bad/season 02", "breaking bad/Season 02"),
                                   ("breaking bad", "Breaking Bad")])
        m = {o["src"]: o["dst"] for o in plan["operations"] if o["op"] == "move" and not o.get("kind")}
        self.assertEqual(m, {"breaking bad/season 02/Breaking.Bad.S02E01.mkv":
                             "breaking bad/season 02/Breaking Bad - s02e01.mkv"})


class Duplicates(unittest.TestCase):
    ROWS = [("Show/Season 1/Show.S01E01.720p.mkv", 500 * MB),
            ("Show/Season 1/Show.S01E01.1080p.mkv", 1500 * MB),
            ("Show/Season 1/Show.S01E01.2160p.mkv", 5000 * MB)]
    PROBES = {"Show/Season 1/Show.S01E01.720p.mkv": probe(720),
              "Show/Season 1/Show.S01E01.1080p.mkv": probe(1080),
              "Show/Season 1/Show.S01E01.2160p.mkv": probe(2160)}

    def keeper(self, policy):
        plan = make_plan(self.ROWS, opts=plan_mod.TvOptions(keep_policy=policy), probes=self.PROBES)
        group = plan["duplicates"][0]
        self.assertEqual(group["status"], "auto")
        h = holds(plan)
        self.assertEqual(len([o for o in h.values() if o["category"] == "duplicate"]), 2)
        return group["keeper_id"]

    def test_highest(self):
        self.assertEqual(self.keeper("highest"), "Show/Season 1/Show.S01E01.2160p.mkv")

    def test_lowest(self):
        self.assertEqual(self.keeper("lowest"), "Show/Season 1/Show.S01E01.720p.mkv")

    def test_smallest(self):
        self.assertEqual(self.keeper("smallest"), "Show/Season 1/Show.S01E01.720p.mkv")

    def test_lowest_respects_min_tier(self):
        probes = dict(self.PROBES)
        probes["Show/Season 1/Show.S01E01.720p.mkv"] = probe(360)
        plan = make_plan(self.ROWS, opts=plan_mod.TvOptions(keep_policy="lowest"), probes=probes)
        self.assertEqual(plan["duplicates"][0]["keeper_id"], "Show/Season 1/Show.S01E01.1080p.mkv")

    def test_unreadable_copy_is_not_kept(self):
        probes = dict(self.PROBES)
        probes["Show/Season 1/Show.S01E01.2160p.mkv"] = ProbeInfo(ok=False, error="no video stream")
        plan = make_plan(self.ROWS, probes=probes)
        self.assertEqual(plan["duplicates"][0]["keeper_id"], "Show/Season 1/Show.S01E01.1080p.mkv")

    def test_without_probe_needs_a_look(self):
        plan = make_plan(self.ROWS, opts=plan_mod.TvOptions(probe=False))
        group = plan["duplicates"][0]
        self.assertEqual(group["status"], "review")
        self.assertTrue(all(o["status"] == "review" for o in holds(plan).values()))

    def test_removed_copy_takes_its_subtitles(self):
        rows = self.ROWS + [("Show/Season 1/Show.S01E01.720p.en.srt", 1000)]
        plan = make_plan(rows, probes=self.PROBES)
        h = holds(plan)
        self.assertIn("Show/Season 1/Show.S01E01.720p.en.srt", h)
        self.assertEqual(h["Show/Season 1/Show.S01E01.720p.en.srt"]["unit_id"],
                         "Show/Season 1/Show.S01E01.720p.mkv")


if __name__ == "__main__":
    unittest.main()


class FakeTvMaze:
    """Stands in for plexfixer.keyless.TvMaze (no network)."""

    def __init__(self, shows):
        self.shows = shows
        self.errors = []

    def search_show(self, name, year=None):
        return self.shows.get(name)

    def lookup_show(self, tvdb_id=None, imdb_id=None, tvmaze_id=None):
        return next((s for s in self.shows.values() if s.get("tvdb_id") == tvdb_id), None)

    def episode_titles(self, show_id):
        return {(1, 1): "Pilot", (2, 1): "The Dundies"} if show_id in (169, 526) else {}


class Online(unittest.TestCase):
    def build(self, rows, shows):
        fs = ListingFS([(rel, size, 1_700_000_000.0) for rel, size in rows], root="/lib/TV")
        settings = Settings()
        result = scan_mod.walk(fs, settings)
        result.root = "/lib/TV"
        scan_mod.find_episodes(result, fs)
        return plan_mod.build_plan(result, settings, plan_mod.TvOptions(probe=False, online=True),
                                   "/lib/_Plex Fixer Holding", "2026-11-26T20:00:00-05:00",
                                   tvmaze=FakeTvMaze(shows))

    def test_sure_matches_fill_year_ids_and_titles(self):
        plan = self.build([("The Office (US)/Season 2/The.Office.US.S02E01.720p.mkv", 60 * MB)], {
            "The Office (US)": {"id": 526, "name": "The Office", "year": 2005, "tvdb_id": 73244,
                                "confidence": "medium"}})
        show = plan["shows"][0]
        self.assertEqual((show["year"], show["tvmaze_id"], show["tvdb_id"], show["target_folder"]),
                         (2005, 526, 73244, "The Office (US) (2005)"))
        self.assertEqual(show["seasons"][0]["episodes"][0]["target"],
                         "The Office (US) (2005)/Season 02/The Office (US) (2005) - s02e01 - The Dundies.mkv")

    def test_name_only_match_never_sets_a_year(self):
        plan = self.build([("The Daily Show/The.Daily.Show.2024.03.18.mkv", 60 * MB)], {
            "The Daily Show": {"id": 66198, "name": "The Daily Show", "year": 2023, "tvdb_id": None,
                               "confidence": "high"}})
        show = plan["shows"][0]
        self.assertEqual((show["year"], show["tvmaze_id"], show["target_folder"]),
                         (None, None, "The Daily Show"))

    def test_unsure_match_is_ignored(self):
        plan = self.build([("Show/Season 1/Show.S01E01.mkv", 60 * MB)], {
            "Show": {"id": 1, "name": "Show", "year": 1999, "tvdb_id": 5, "confidence": "low"}})
        show = plan["shows"][0]
        self.assertEqual((show["year"], show["tvmaze_id"], show["tvdb_id"]), (None, None, None))


class StableTitles(unittest.TestCase):
    def test_online_titles_read_back_the_same(self):
        rows = [("Breaking Bad (2008)/Season 01/Breaking.Bad.S01E02.mkv", 60 * MB),
                ("Breaking Bad (2008)/Season 01/Breaking.Bad.S01E03.mkv", 60 * MB),
                ("Breaking Bad (2008)/Season 01/Breaking.Bad.S01E04.mkv", 60 * MB)]
        fs = ListingFS([(rel, size, 1_700_000_000.0) for rel, size in rows], root="/lib/TV")
        settings = Settings()
        result = scan_mod.walk(fs, settings)
        result.root = "/lib/TV"
        scan_mod.find_episodes(result, fs)

        class Tv(FakeTvMaze):
            def episode_titles(self, show_id):
                return {(1, 2): "Cat's in the Bag...", (1, 3): "Pilot [Part 2]",
                        (1, 4): "What: A Title?"}

        tv = Tv({"Breaking Bad (2008)": {"id": 169, "name": "Breaking Bad", "year": 2008,
                                         "tvdb_id": 81189, "confidence": "high"}})
        plan = plan_mod.build_plan(result, settings, plan_mod.TvOptions(probe=False, online=True),
                                   "/lib/_Plex Fixer Holding", "x", tvmaze=tv)
        targets = sorted(o["dst"] for o in plan["operations"] if o["op"] == "move")
        self.assertEqual(targets, [
            "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e02 - Cat's in the Bag.mkv",
            "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e03 - Pilot.mkv",
            "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e04 - What - A Title.mkv"])
        # and those names plan nothing on the next scan, even without the lookup
        again = make_plan([(t, 60 * MB) for t in targets])
        self.assertEqual(again["operations"], [])
