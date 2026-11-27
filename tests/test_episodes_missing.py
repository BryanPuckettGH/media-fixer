"""Tests for plexfixer.episodes_missing (the missing TV episodes report).

TVmaze is never called: a fake http_get serves REAL TVmaze answers saved in
tests/fixtures/episodes_missing/ (Breaking Bad id 169 and The Office (US) id 526
episode lists with specials, two name searches and one show; fetched 2026-11-26,
summaries and images trimmed) to the real keyless.TvMaze, so its parsing is tested
too. tv-report/tv-plan.json is a tv-plan in the contract's shape (fake library root).
"""
from __future__ import annotations

import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from plexfixer import episodes_missing as em
from plexfixer import keyless

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures", "episodes_missing")
PLAN_DIR = os.path.join(FX, "tv-report")
TODAY = datetime.date(2026, 11, 26)


def fixture(name: str) -> bytes:
    with open(os.path.join(FX, name), "rb") as fh:
        return fh.read()


def office_show() -> bytes:
    rows = json.loads(fixture("tvm_search_the_office.json"))
    return json.dumps([r["show"] for r in rows if r["show"]["id"] == 526][0]).encode()


class FakeWeb:
    """http_get(url, headers) for keyless.TvMaze, answering from the saved TVmaze fixtures."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append(url)
        if self.fail:
            raise OSError("Network is unreachable")
        assert headers.get("User-Agent", "").startswith("PlexFixer/2.0"), headers
        assert url.startswith("https://api.tvmaze.com/"), url
        if url.endswith("/shows/169/episodes?specials=1"):
            return 200, fixture("tvm_eps_169.json")
        if url.endswith("/shows/526/episodes?specials=1"):
            return 200, fixture("tvm_eps_526.json")
        if url.endswith("/shows/169") or "lookup/shows?thetvdb=81189" in url:
            return 200, fixture("tvm_show_169.json")
        if "lookup/shows?thetvdb=73244" in url:
            return 200, office_show()
        if "search/shows?q=the%20office" in url:
            return 200, fixture("tvm_search_the_office.json")
        if "search/shows?q=breaking%20bad" in url:
            return 200, fixture("tvm_search_breaking_bad.json")
        if "search/shows?" in url:
            return 200, b"[]"
        return 404, b""

    def searched(self):
        return [u for u in self.calls if "search/shows" in u]


def tvmaze(web=None):
    return keyless.TvMaze(http_get=web or FakeWeb(), cache_dir=None, min_interval=0)


def plan_shows():
    return em.load_plan(os.path.join(PLAN_DIR, "tv-plan.json"))[1]


def show_with(title="Breaking Bad", year=2008, tvmaze_id=169, episodes=(), **kw):
    """A PresentShow holding (season, [numbers]) pairs."""
    show = em.PresentShow(title=title, year=year, search_name=title, tvmaze_id=tvmaze_id, **kw)
    for season, numbers in episodes:
        show.add(season, numbers, f"{title}/Season {season}/{title} s{season:02d}e{numbers[0]:02d}.mkv")
    return show


def bb_episodes():
    return tvmaze().episodes(169)


def by_title(report):
    return {s["title"]: s for s in report["shows"]}


class PlanReportTest(unittest.TestCase):
    """The fixture tv-plan.json against the real TVmaze episode lists."""

    @classmethod
    def setUpClass(cls):
        cls.web = FakeWeb()
        cls.report = em.build_report(plan_shows(), tvmaze(cls.web), TODAY,
                                     now=datetime.datetime(2026, 11, 26, 21, 0, 0))
        cls.shows = by_title(cls.report)

    def test_top_level_shape(self):
        r = self.report
        for key in ("generated_at", "shows", "summary"):
            self.assertIn(key, r)
        self.assertEqual(r["kind"], "missing-episodes")
        self.assertEqual(r["today"], "2026-11-26")
        self.assertIn("TVmaze", r["credit"])
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["summary"], {
            "shows": 4, "complete_shows": 0, "missing_aired": 187, "incomplete_shows": 2,
            "matched": 2, "upcoming": 0, "unknown_present": 1, "not_sure": 1, "not_found": 1,
            "lookup_failed": 0, "specials_counted": False})
        for show in r["shows"]:
            for key in ("title", "year", "tvmaze_id", "confidence", "seasons", "upcoming",
                        "unknown_present", "status", "message"):
                self.assertIn(key, show)
        json.dumps(r)                                 # JSON-ready

    def test_breaking_bad_missing_with_real_titles_and_dates(self):
        bb = self.shows["Breaking Bad"]
        self.assertEqual((bb["status"], bb["tvmaze_id"], bb["confidence"], bb["match"]),
                         ("incomplete", 169, "high", "tvmaze_id"))
        seasons = {s["season"]: s for s in bb["seasons"]}
        self.assertEqual(sorted(seasons), [1, 2, 3, 4, 5])     # specials are not a season
        self.assertTrue(all(seasons[n]["complete"] for n in (1, 2, 3)))
        self.assertEqual((seasons[1]["have"], seasons[1]["total_aired"]), (7, 7))
        self.assertEqual(seasons[4]["missing"], [
            {"episode": 5, "title": "Shotgun", "airdate": "2011-08-14"},
            {"episode": 6, "title": "Cornered", "airdate": "2011-08-21"}])
        self.assertEqual(seasons[5]["missing"],
                         [{"episode": 14, "title": "Ozymandias", "airdate": "2013-09-15"}])
        self.assertEqual((seasons[5]["have"], seasons[5]["total_aired"], seasons[5]["status"]),
                         (15, 16, "incomplete"))
        self.assertEqual((bb["have"], bb["total_aired"], bb["missing_aired"]), (59, 62, 3))
        self.assertEqual(bb["upcoming"], [])
        self.assertIn("3 episodes that already aired are missing", bb["message"])

    def test_duplicate_copy_counts_once_and_misnumbered_file_is_reported(self):
        bb = self.shows["Breaking Bad"]
        self.assertEqual(bb["unknown_present"], [{
            "season": 5, "episode": 17, "airdate": None,
            "files": ["Breaking Bad/Season 5/Breaking.Bad.S05E17.1080p.mkv"]}])

    def test_specials_listed_not_counted_and_matched_by_title(self):
        bb = self.shows["Breaking Bad"]
        self.assertEqual(bb["specials"], [{
            "season": 5, "title": "El Camino: A Breaking Bad Movie", "airdate": "2019-10-11",
            "type": "significant_special", "aired": True, "found": True}])
        office = self.shows["The Office (US)"]
        self.assertEqual([(s["title"], s["found"]) for s in office["specials"]],
                         [("Retrospective", False)])
        self.assertNotIn(0, [s["season"] for s in office["seasons"]])

    def test_office_found_by_tvdb_id_multi_episode_file_and_whole_seasons(self):
        office = self.shows["The Office (US)"]
        self.assertEqual((office["tvmaze_id"], office["match"], office["confidence"]),
                         (526, "tvdb_id", "high"))
        self.assertTrue(any("lookup/shows?thetvdb=73244" in u for u in self.web.calls))
        seasons = {s["season"]: s for s in office["seasons"]}
        self.assertEqual(sorted(seasons), list(range(1, 10)))
        self.assertEqual(seasons[1]["status"], "complete")
        self.assertEqual([m["episode"] for m in seasons[2]["missing"]], list(range(11, 23)))
        for n in range(3, 9):
            self.assertEqual(seasons[n]["status"], "not_in_library")
            self.assertEqual(seasons[n]["have"], 0)
        s9 = seasons[9]                                    # s09e24-e25 = "Finale (1)" + "(2)"
        self.assertEqual((s9["have"], s9["total_aired"]), (2, 25))
        self.assertNotIn(24, [m["episode"] for m in s9["missing"]])
        self.assertNotIn(25, [m["episode"] for m in s9["missing"]])
        self.assertEqual(office["missing_aired"], 184)
        self.assertIn("seasons 3-8", office["message"])

    def test_low_confidence_show_is_not_guessed(self):
        unsure = self.shows["The Office"]
        self.assertEqual((unsure["status"], unsure["confidence"], unsure["tvmaze_id"]),
                         ("not_sure", "low", None))
        self.assertEqual((unsure["seasons"], unsure["missing_aired"]), ([], 0))
        self.assertEqual(unsure["possible_match"]["tvmaze_id"], 526)
        self.assertIn("Not sure which show this is", unsure["message"])

    def test_unknown_show_is_not_found(self):
        self.assertEqual(self.shows["Zzyzx Road Trip"]["status"], "not_found")

    def test_known_tvmaze_id_needs_no_search(self):
        searched = " ".join(self.web.searched())
        self.assertNotIn("breaking", searched)
        self.assertEqual(sum(1 for u in self.web.calls if "/shows/169/episodes" in u), 1)


class TodayAndSpecialsTest(unittest.TestCase):

    def test_not_yet_aired_episodes_are_upcoming_not_missing(self):
        show = show_with(episodes=[(s, [n]) for s, count in ((1, 7), (2, 13), (3, 13), (4, 13))
                                   for n in range(1, count + 1)] + [(5, [n]) for n in range(1, 11)])
        result = em.compare_show(show, bb_episodes(), datetime.date(2013, 8, 20))
        self.assertEqual(result["missing_aired"], 0)
        s5 = [s for s in result["seasons"] if s["season"] == 5][0]
        self.assertEqual((s5["have"], s5["total_aired"], s5["total"], s5["complete"]),
                         (10, 10, 16, True))
        self.assertEqual([(u["season"], u["episode"]) for u in result["upcoming"]],
                         [(5, n) for n in range(11, 17)])
        self.assertEqual(result["upcoming"][0],
                         {"season": 5, "episode": 11, "title": "Confessions",
                          "airdate": "2013-08-25"})

    def test_episode_airing_today_counts_as_aired(self):
        show = show_with(episodes=[(1, [1])])
        result = em.compare_show(show, bb_episodes(), datetime.date(2008, 1, 27))
        s1 = result["seasons"][0]
        self.assertEqual((s1["total_aired"], [m["episode"] for m in s1["missing"]]), (2, [2]))

    def test_present_but_not_aired_yet(self):
        show = show_with(episodes=[(1, [1]), (1, [2])])
        s1 = em.compare_show(show, bb_episodes(), datetime.date(2008, 1, 21))["seasons"][0]
        self.assertEqual((s1["have"], s1["total_aired"], s1["have_not_aired"]), (1, 1, 1))

    def test_whole_future_season(self):
        eps = [{"season": 1, "number": 1, "name": "A", "airdate": "2026-01-01", "type": "regular"},
               {"season": 2, "number": 1, "name": "B", "airdate": "2027-03-01", "type": "regular"},
               {"season": 2, "number": 2, "name": "C", "airdate": None, "type": "regular"}]
        result = em.compare_show(show_with(tvmaze_id=1, episodes=[(1, [1])]), eps, TODAY)
        self.assertEqual([s["status"] for s in result["seasons"]], ["complete", "not_aired_yet"])
        self.assertEqual([(u["episode"], u["airdate"]) for u in result["upcoming"]],
                         [(1, "2027-03-01"), (2, None)])

    def test_include_specials_counts_missing_specials(self):
        office = show_with("The Office (US)", 2005, 526, episodes=[(1, [n]) for n in range(1, 7)])
        eps = tvmaze().episodes(526)
        normal = em.compare_show(office, eps, TODAY)
        counted = em.compare_show(office, eps, TODAY, include_specials=True)
        self.assertEqual(counted["missing_aired"], normal["missing_aired"] + 1)
        s0 = counted["seasons"][0]
        self.assertEqual((s0["season"], s0["have"], s0["total_aired"]), (0, 0, 1))
        self.assertEqual(s0["missing"], [{"episode": None, "title": "Retrospective",
                                          "airdate": "2013-05-16", "tvmaze_season": 9}])

    def test_include_specials_found_by_title_or_air_date(self):
        bb = show_with(episodes=[(1, [1])])
        bb.add(0, [1], "Breaking Bad/Specials/El Camino.mkv", title="El Camino")
        s0 = em.compare_show(bb, bb_episodes(), TODAY, include_specials=True)["seasons"][0]
        self.assertEqual((s0["have"], s0["missing"]), (1, []))
        dated = show_with(episodes=[(1, [1])])
        dated.add(0, [], "Breaking Bad/Specials/Breaking Bad - 2019-10-11.mkv",
                  air_date="2019-10-11")
        s0 = em.compare_show(dated, bb_episodes(), TODAY, include_specials=True)["seasons"][0]
        self.assertEqual(s0["have"], 1)

    def test_specials_never_unknown(self):
        show = show_with(episodes=[(1, [1]), (0, [7])])
        result = em.compare_show(show, bb_episodes(), TODAY)
        self.assertEqual(result["unknown_present"], [])
        self.assertEqual(result["specials_in_library"], 1)

    def test_date_based_files_match_by_air_date(self):
        show = show_with(episodes=[])
        show.add(2008, [], "Breaking Bad/Season 2008/Breaking Bad - 2008-01-20.mkv",
                 air_date="2008-01-20")
        show.add(2008, [], "Breaking Bad/Season 2008/Breaking Bad - 2008-01-21.mkv",
                 air_date="2008-01-21")
        result = em.compare_show(show, bb_episodes(), TODAY)
        s1 = result["seasons"][0]
        self.assertEqual(s1["have"], 1)
        self.assertNotIn(1, [m["episode"] for m in s1["missing"]])
        self.assertEqual(result["unknown_present"], [{
            "season": 2008, "episode": None, "airdate": "2008-01-21",
            "files": ["Breaking Bad/Season 2008/Breaking Bad - 2008-01-21.mkv"]}])


class MatchingTest(unittest.TestCase):

    def test_year_or_country_makes_search_sure(self):
        for title, year in (("The Office", 2005), ("The Office (US)", None)):
            show = show_with(title, year, None, episodes=[(1, [1])])
            report = em.build_report([show], tvmaze(), TODAY)
            entry = report["shows"][0]
            self.assertEqual((entry["tvmaze_id"], entry["match"]), (526, "search"), title)
            self.assertIn(entry["confidence"], ("high", "medium"))

    def test_plan_low_confidence_id_is_not_trusted(self):
        show = show_with(episodes=[(1, [1])], confidence="low")
        entry = em.build_report([show], tvmaze(), TODAY)["shows"][0]
        self.assertEqual(entry["status"], "not_sure")
        self.assertEqual(entry["seasons"], [])

    def test_two_folders_of_one_show_are_merged(self):
        first = show_with("Breaking Bad", None, None, episodes=[(1, [n]) for n in range(1, 8)])
        second = show_with("Breaking Bad (2008)", 2008, None, episodes=[(2, [1])],
                           tvdb_id=81189)
        report = em.build_report([first, second], tvmaze(), TODAY)
        self.assertEqual(len(report["shows"]), 1)
        entry = report["shows"][0]
        self.assertEqual(entry["also_named"], ["Breaking Bad (2008)"])
        seasons = {s["season"]: s for s in entry["seasons"]}
        self.assertTrue(seasons[1]["complete"])
        self.assertEqual(seasons[2]["have"], 1)
        self.assertEqual(report["summary"]["shows"], 1)

    def test_tvmaze_unreachable_every_show_fails(self):
        web = FakeWeb(fail=True)
        with mock.patch.object(keyless, "_sleep", lambda seconds: None):
            report = em.build_report([show_with(episodes=[(1, [1])]),
                                      show_with("Fargo", 2014, None, episodes=[(1, [1])]),
                                      show_with("Lost", 2004, None, episodes=[(1, [1])])],
                                     tvmaze(web), TODAY)
        self.assertEqual([s["status"] for s in report["shows"]], ["lookup_failed"] * 3)
        self.assertTrue(all("Could not reach" in s["problem"] for s in report["shows"]))
        self.assertTrue(report["errors"])
        self.assertEqual(report["summary"]["lookup_failed"], 3)

    def test_fake_object_instead_of_tvmaze(self):
        class FakeTv:
            errors = []
            disabled_reason = None

            def search_show(self, name, year=None):
                return {"id": 7, "name": name, "year": year, "confidence": "medium"}

            def lookup_show(self, **ids):
                return None

            def episodes(self, show_id):
                return [{"season": 1, "number": n, "name": f"Ep {n}", "airdate": "2020-01-0%d" % n,
                         "type": "regular"} for n in (1, 2, 3)]

        report = em.build_report([show_with("Some Show", 2020, None, episodes=[(1, [1, 2])])],
                                 FakeTv(), TODAY)
        entry = report["shows"][0]
        self.assertEqual((entry["tvmaze_id"], entry["confidence"], entry["missing_aired"]),
                         (7, "medium", 1))
        self.assertEqual(entry["seasons"][0]["missing"],
                         [{"episode": 3, "title": "Ep 3", "airdate": "2020-01-03"}])


class ListingParserTest(unittest.TestCase):
    LINES = [
        "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e01 - Pilot.mkv",
        "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e02-e03 - Two Parter.mkv",
        "Breaking Bad (2008)/Season 01/Breaking.Bad.S01E04.720p.HDTV.x264.mkv",
        "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e05.en.srt",
        "Breaking Bad (2008)/Season 01/Featurettes/Making of s01e01.mkv",
        "Breaking Bad (2008)/Season 01/Breaking Bad - s01e06 - sample.mkv",
        "Breaking Bad (2008)/Season 01/Pilot s01e01-behindthescenes.mkv",
        "Breaking Bad (2008)/Specials/Breaking Bad - s00e01 - El Camino.mkv",
        "Breaking Bad (2008)/Season 02/2x01 - Seven Thirty-Seven.avi",
        "Breaking Bad (2008)/Season 02/Episode 2.mkv",
        "Breaking.Bad.S03E01E02.No.Mas.mkv",
        "The Office (US) (2005) {tvdb-73244}/Season 09/The Office (US) - S09E24E25 - Finale.mkv",
        "The Colbert Report (2005)/Season 08/The Colbert Report (2005) - 2011-11-15 - Elijah Wood.avi",
        "/Media/TV/Doctor Who (2005)/Season 1/Doctor Who (2005) - s01e01.mkv",
        "C:\\TV\\Fargo (2014)\\Season 1\\Fargo - S01E01-03.mkv",
        "",
        "# a comment",
        "Notes/readme.txt",
    ]

    def setUp(self):
        self.shows = {s.title: s for s in em.parse_listing(self.LINES)}

    def test_shows_found(self):
        self.assertEqual(sorted(self.shows), ["Breaking Bad", "Doctor Who", "Fargo",
                                              "The Colbert Report", "The Office (US)"])

    def test_breaking_bad_episodes(self):
        bb = self.shows["Breaking Bad"]
        self.assertEqual(bb.year, 2008)
        self.assertEqual(sorted(bb.episodes), [(0, 1), (1, 1), (1, 2), (1, 3), (1, 4),
                                               (2, 1), (2, 2), (3, 1), (3, 2)])
        self.assertEqual(bb.titles[(0, 1)], "El Camino")

    def test_ids_ranges_dates_and_paths(self):
        office = self.shows["The Office (US)"]
        self.assertEqual((office.year, office.tvdb_id, sorted(office.episodes)),
                         (2005, 73244, [(9, 24), (9, 25)]))
        self.assertEqual(sorted(self.shows["Fargo"].episodes), [(1, 1), (1, 2), (1, 3)])
        self.assertEqual(self.shows["Fargo"].year, 2014)
        colbert = self.shows["The Colbert Report"]
        self.assertEqual(colbert.episodes, {})
        self.assertEqual(list(colbert.dated), ["2011-11-15"])
        self.assertEqual(colbert.dated["2011-11-15"][0][0], 8)
        self.assertEqual(sorted(self.shows["Doctor Who"].episodes), [(1, 1)])

    def test_markers(self):
        self.assertEqual(em.parse_marker("Show.S01E01.1080p.x264")[:3], (1, [1], None))
        self.assertEqual(em.parse_marker("Show - s02e01-e03")[:3], (2, [1, 2, 3], None))
        self.assertEqual(em.parse_marker("Show - s01e01-1080p")[:3], (1, [1], None))
        self.assertEqual(em.parse_marker("Show 1920x1080"), None)
        self.assertEqual(em.parse_marker("Show - 2024.03.15")[:3], (None, [], "2024-03-15"))
        self.assertEqual(em.parse_marker("Show - 2024-13-45"), None)
        self.assertEqual(em.parse_marker("Episode 4"), None)
        self.assertEqual(em.parse_marker("Episode 4", season_known=True)[:3], (None, [4], None))
        self.assertEqual(em.season_folder_number("Season 03"), 3)
        self.assertEqual(em.season_folder_number("Specials"), 0)
        self.assertEqual(em.season_folder_number("S2"), 2)
        self.assertIsNone(em.season_folder_number("Featurettes"))

    def test_listing_report_end_to_end(self):
        report = em.build_report(em.parse_listing(self.LINES[:12]), tvmaze(), TODAY)
        bb = by_title(report)["Breaking Bad"]
        self.assertEqual((bb["tvmaze_id"], bb["match"]), (169, "search"))
        s1 = [s for s in bb["seasons"] if s["season"] == 1][0]
        self.assertEqual((s1["have"], [m["episode"] for m in s1["missing"]]), (4, [5, 6, 7]))


class CliTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-episodes-missing-")
        self.report_dir = os.path.join(self.tmp, "2026-11-26_20-00-00 tv")
        shutil.copytree(PLAN_DIR, self.report_dir)
        self.cache = os.path.join(self.tmp, "cache")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_main(self, *args, web=None):
        out, err = io.StringIO(), io.StringIO()
        code = em.main(list(args), tvmaze=tvmaze(web), stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def events(self, stdout):
        return [json.loads(line) for line in stdout.splitlines()]

    def test_json_progress_writes_report_next_to_plan(self):
        code, out, err = self.run_main(self.report_dir, "--json-progress", "--today",
                                       "2026-11-26", "--cache-dir", self.cache)
        self.assertEqual(code, 0, err)
        events = self.events(out)                      # stdout: only JSON lines
        self.assertEqual(events[0], {"event": "phase", "phase": "scan",
                                     "message": "Reading the TV report"})
        self.assertIn("progress", [e["event"] for e in events])
        done = events[-1]
        self.assertEqual((done["event"], done["command"], done["exit"]),
                         ("done", "missing-episodes", 0))
        path = os.path.join(self.report_dir, "missing-episodes.json")
        self.assertEqual(done["result"], path)
        self.assertEqual(done["summary"]["missing_aired"], 187)
        with open(path, encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(report["summary"]["complete_shows"], 0)
        self.assertEqual(report["source"], os.path.join(self.report_dir, "tv-plan.json"))
        self.assertIn("Saved:", err)                    # human text on stderr
        self.assertEqual([n for n in os.listdir(self.report_dir) if n.startswith(".")], [])

    def test_out_file_and_include_specials_without_json(self):
        target = os.path.join(self.tmp, "elsewhere", "report.json")
        code, out, err = self.run_main(self.report_dir, "--out", target, "--include-specials",
                                       "--today", "2026-11-26", "--no-cache")
        self.assertEqual(code, 0, err)
        self.assertIn("Saved: " + target, out)          # human text on stdout without JSON
        with open(target, encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertTrue(report["include_specials"])
        self.assertEqual(report["summary"]["missing_aired"], 188)   # + the Office special
        self.assertFalse(os.path.exists(os.path.join(self.report_dir, "missing-episodes.json")))

    def test_plan_file_and_listing_file_inputs(self):
        code, _, err = self.run_main(os.path.join(self.report_dir, "tv-plan.json"), "--today",
                                     "2026-11-26")
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(self.report_dir, "missing-episodes.json")))
        listing = os.path.join(self.tmp, "files.txt")
        with open(listing, "w", encoding="utf-8") as fh:
            fh.write("\n".join(ListingParserTest.LINES[:3]) + "\n")
        code, _, err = self.run_main(listing, "--today", "2026-11-26")
        self.assertEqual(code, 0, err)
        with open(os.path.join(self.tmp, "missing-episodes.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["shows"][0]["tvmaze_id"], 169)

    def test_from_folder_reads_names_only_and_needs_out(self):
        library = os.path.join(self.tmp, "TV Shows")
        season = os.path.join(library, "Breaking Bad (2008)", "Season 01")
        os.makedirs(season)
        for n in (1, 2, 4):
            open(os.path.join(season, f"Breaking Bad (2008) - s01e0{n}.mkv"), "w").close()
        before = sorted(os.listdir(season))
        code, out, _ = self.run_main(library, "--from-folder", "--json-progress")
        self.assertEqual(code, 2)
        self.assertEqual(self.events(out)[-1]["event"], "error")
        code, _, _ = self.run_main(library, "--from-folder", "--out",
                                   os.path.join(library, "report.json"))
        self.assertEqual(code, 2)                        # never writes into the library
        target = os.path.join(self.tmp, "from-folder.json")
        code, _, err = self.run_main(library, "--from-folder", "--out", target,
                                     "--today", "2026-11-26")
        self.assertEqual(code, 0, err)
        with open(target, encoding="utf-8") as fh:
            s1 = json.load(fh)["shows"][0]["seasons"][0]
        self.assertEqual([m["episode"] for m in s1["missing"]], [3, 5, 6, 7])
        self.assertEqual(sorted(os.listdir(season)), before)

    def test_out_inside_plan_root_refused(self):
        plan_path = os.path.join(self.report_dir, "tv-plan.json")
        with open(plan_path, encoding="utf-8") as fh:
            plan = json.load(fh)
        plan["root"] = os.path.join(self.tmp, "TV Shows")
        with open(plan_path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        code, out, _ = self.run_main(self.report_dir, "--out",
                                     os.path.join(self.tmp, "TV Shows", "x.json"))
        self.assertEqual(code, 2)
        self.assertIn("never writes into your library", out)   # human text: stdout here
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "TV Shows")))

    def test_path_problems_exit_2(self):
        movie = os.path.join(self.tmp, "movie report")
        os.makedirs(movie)
        with open(os.path.join(movie, "plan.json"), "w", encoding="utf-8") as fh:
            fh.write('{"operations": []}')
        broken = os.path.join(self.tmp, "broken")
        os.makedirs(broken)
        with open(os.path.join(broken, "tv-plan.json"), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        cases = [(os.path.join(self.tmp, "nope"), "does not exist"),
                 (movie, "movie report"), (broken, "damaged"),
                 (self.tmp, "There is no tv-plan.json")]
        for path, words in cases:
            code, out, err = self.run_main(path, "--json-progress")
            self.assertEqual(code, 2, path)
            last = self.events(out)[-1]
            self.assertEqual((last["event"], last["exit"]), ("error", 2))
            self.assertIn(words, last["message"])
        code, out, _ = self.run_main(self.report_dir, "--today", "26/11/2026", "--json-progress")
        self.assertEqual(code, 2)
        self.assertIn("--today", self.events(out)[-1]["message"])

    def test_unreachable_tvmaze_exit_1_but_report_written(self):
        with mock.patch.object(keyless, "_sleep", lambda seconds: None):
            code, out, err = self.run_main(self.report_dir, "--json-progress",
                                           web=FakeWeb(fail=True))
        self.assertEqual(code, 1, err)
        last = self.events(out)[-1]
        self.assertEqual((last["event"], last["exit"]), ("error", 1))
        self.assertIn("Could not check any show on TVmaze", last["message"])
        self.assertTrue(os.path.isfile(last["result"]))

    def test_default_cache_dir(self):
        with mock.patch.dict(os.environ, {"PLEXFIXER_HOME": self.tmp}, clear=False):
            os.environ.pop("PLEXFIXER_CACHE_DIR", None)
            self.assertEqual(em.default_cache_dir(),
                             os.path.join(self.tmp, "reports", ".cache"))
            self.assertEqual(em.default_cache_dir("/x"), os.path.join("/x", "reports", ".cache"))
        with mock.patch.dict(os.environ, {"PLEXFIXER_CACHE_DIR": self.cache}):
            self.assertEqual(em.default_cache_dir(), self.cache)


if __name__ == "__main__":
    unittest.main()
