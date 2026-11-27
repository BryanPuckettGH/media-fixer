"""Tests for plexfixer.split (moving TV shows out of a mixed movie folder)."""
import contextlib
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from plexfixer import split

# Only this module's own name rules, so results do not depend on plexfixer.tv's progress.
os.environ[split.NO_TV_PARSER_ENV] = "1"

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_LISTING = os.path.join(PROJECT, "tests", "fixtures", "private", "real_listing.tsv")
BLUEY ="Bluey (2018) [S02] [1080p] [WEBRip] [5.1] [YTS.MX]"

TV_FILES = [
    BLUEY + "/Bluey.2018.S02E01.1080p.WEBRip.x264-[YTS.MX].mp4",
    BLUEY + "/Bluey.2018.S02E02.1080p.WEBRip.x264-[YTS.MX].mp4",
    BLUEY + "/Bluey.2018.S02E01.1080p.WEBRip.x264-[YTS.MX].en.srt",
    "Breaking Bad (2008)/Season 1/Breaking.Bad.S01E01.Pilot.mkv",
    "Breaking Bad (2008)/Season 2/Breaking.Bad.S02E01.mkv",
    "Breaking Bad (2008)/poster.jpg",
    "Friends/Season 1/01 - The Pilot.avi",
    "Friends/Season 1/02 - The Sonogram.avi",
    "Doctor.Who.2005.S01E01.Rose.720p-GRP/Doctor.Who.2005.S01E01.Rose.720p.mkv",
    "The.Office.US.S03E04.720p.HDTV.mkv",
    "The.Office.US.S03E04.720p.HDTV.en.srt",
    "The.Office.US.S03E04.720p.HDTV.nfo",
    "The.Office.US.S03E04.720p.HDTV-thumb.jpg",
    "the.daily.show.2024.03.14.guest.mkv",
    "the.daily.show.2024.03.15.guest.mkv",
    "show.name.s1e2.mkv",
    "Some Show 1x01.avi",
    "Some Show 1x02.avi",
]
REVIEW_FILES = [
    "Lost 1x05.avi",                                  # one weak 1x05 name only
    "Mixed Stuff/Show.S01E01.mkv",                    # an episode next to a movie
    "Mixed Stuff/Some.Movie.2010.1080p.mkv",
]
MOVIE_FILES = [
    "2001 A Space Odyssey (1968)/2001.A.Space.Odyssey.1968.1080p.BluRay.mkv",
    "Se7en (1995)/Se7en.1995.1080p.mkv",
    "Se7en (1995)/Se7en.1995.1080p.en.srt",
    "Ocean's Eleven (2001)/Oceans.Eleven.2001.720p.mkv",
    "21 Jump Street (2012)/21.Jump.Street.2012.mkv",
    "1917 (2019)/1917.2019.2160p.mkv",
    "2012 (2009)/2012.2009.mkv",
    "10x10 (2018)/10x10.2018.1080p.mkv",
    "Open Season 2 (2008)/Open.Season.2.2008.mkv",
    "Series 7 The Contenders (2001)/Series.7.The.Contenders.2001.mkv",
    "S1m0ne (2002)/S1m0ne.2002.mkv",
    "Star Wars Episode I - The Phantom Menace (1999)/Star.Wars.Episode.1.The.Phantom.Menace.1999.mkv",
    "Toy Story (1995)/Toy.Story.1995.mkv",
    "Toy Story (1995)/Featurettes/Toy.Story.Toons.S01E01.mkv",   # an extra, not a show
    "Ocean's 8 (2018).mkv",
    "Ocean's 8 (2018).en.srt",
    "Apollo.13.1995.mkv",
]
AUTO_IDS = {
    BLUEY, "Breaking Bad (2008)", "Friends", "Doctor.Who.2005.S01E01.Rose.720p-GRP",
    "The.Office.US.S03E04.720p.HDTV.mkv", "the.daily.show.2024.03.14.guest.mkv",
    "the.daily.show.2024.03.15.guest.mkv", "show.name.s1e2.mkv", "Some Show 1x01.avi",
    "Some Show 1x02.avi",
}
REVIEW_IDS = {"Lost 1x05.avi", "Mixed Stuff"}


def _make(base, relpaths, start=1):
    for n, rel in enumerate(relpaths, start):
        path = os.path.join(base, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(b"x" * (100 + n))
        os.utime(path, (1_600_000_000 + n, 1_600_000_000 + n))


def _snapshot(base):
    """Every folder and file below base (holding folder left out), with sizes and dates."""
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d != split.HOLDING_NAME)
        rel_dir = os.path.relpath(dirpath, base)
        for d in dirnames:
            out.append(("dir", os.path.normpath(os.path.join(rel_dir, d))))
        for f in sorted(filenames):
            st = os.stat(os.path.join(dirpath, f))
            out.append(("file", os.path.normpath(os.path.join(rel_dir, f)), st.st_size,
                        int(st.st_mtime)))
    return sorted(out)


def run_split(*argv):
    """Run the command in this process; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = split.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class NameRulesTest(unittest.TestCase):
    def test_episode_names(self):
        cases = {
            "Bluey.2018.S02E01.Dance.Mode.1080p.WEBRip": ("strong", 2, [1]),
            "show.s1e2.720p": ("strong", 1, [2]),
            "Show S01E01E02": ("strong", 1, [1, 2]),
            "Show.S01E01-E02.720p": ("strong", 1, [1, 2]),
            "Show.S01E05.720p": ("strong", 1, [5]),
            "Show.Season 1 Episode 2": ("strong", 1, [2]),
            "Friends 1x05": ("weak", 1, [5]),
        }
        for name, (strength, season, eps) in cases.items():
            info = split.episode_info(name)
            self.assertIsNotNone(info, name)
            self.assertEqual((info["strength"], info["season"], info["episodes"]),
                             (strength, season, eps), name)
        daily = split.episode_info("The.Daily.Show.2024.03.15.Guest")
        self.assertEqual((daily["strength"], daily["date"]), ("date", "2024-03-15"))
        south_park = split.episode_info("South Park S019E07  2015 HDTV x264 - FUM")
        self.assertEqual((south_park["season"], south_park["episodes"]), (19, [7]))
        self.assertEqual(split.clean_show(south_park["prefix"])[0], "South Park")

    @unittest.skipUnless(os.path.exists(REAL_LISTING), "private listing fixture not present")
    def test_real_movie_library_names_have_no_tv(self):
        """The private movie listing, when present, has no TV names."""
        tops = {}
        with open(REAL_LISTING, encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 3 or parts[0].endswith("/") or "/" not in parts[0]:
                    continue
                top, rest = parts[0].split("/", 1)
                if top.startswith("."):
                    continue
                files, dirs = tops.setdefault(top, ([], set()))
                files.append((rest, int(parts[1]), float(parts[2])))
                bits = rest.split("/")
                dirs.update("/".join(bits[:i]) for i in range(1, len(bits)))
        self.assertGreater(len(tops), 1000)
        found = [top for top, (files, dirs) in tops.items()
                 if split.classify_folder(top, sorted(files), sorted(dirs))]
        self.assertEqual(found, [])

    def test_movie_titles_with_numbers_are_not_episodes(self):
        for name in ("2001.A.Space.Odyssey.1968.1080p", "Se7en.1995.1080p", "Oceans.Eleven.2001",
                     "Ocean's Eleven (2001)", "21.Jump.Street.2012.1080p", "1917.2019.2160p",
                     "2012.2009.BluRay", "10x10.2018.1080p", "Open.Season.2.2008",
                     "Series.7.The.Contenders.2001", "S1m0ne.2002",
                     "Star Wars - Episode 1 - The Phantom Menace (1999)", "Apollo.13.1995",
                     "Super.8.2011.1920x1080", "E.T.1982", "300.2006", "District.9.2009"):
            self.assertIsNone(split.episode_info(name), name)

    def test_folder_names_and_shows(self):
        m = split.folder_marker(BLUEY)
        self.assertEqual((m["kind"], m["season"]), ("season", 2))
        self.assertEqual(split.clean_show(m["prefix"]), ("Bluey", 2018))
        self.assertEqual(split.clean_show("Breaking.Bad.")[0], "Breaking Bad")
        self.assertEqual(split.season_dir_number("Season 01"), 1)
        self.assertEqual(split.season_dir_number("S02"), 2)
        self.assertIsNone(split.season_dir_number("Seasoning"))
        self.assertIsNone(split.folder_marker("The Office (US)"))


class SplitTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-split-test-")
        self.base = os.path.join(self.tmp, "Media")
        self.movies = os.path.join(self.base, "Movies")
        self.tv = os.path.join(self.base, "TV Shows")
        self.report = os.path.join(self.tmp, "report")
        _make(self.movies, TV_FILES + REVIEW_FILES + MOVIE_FILES)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def scan(self, *extra):
        code, out, err = run_split("scan", self.movies, "--tv-dest", self.tv, "--out", self.report,
                                   *extra)
        self.assertEqual(code, 0, out + err)
        with open(os.path.join(self.report, split.PLAN_NAME), encoding="utf-8") as fh:
            return json.load(fh)

    def run_dirs(self):
        holding = os.path.join(self.base, split.HOLDING_NAME)
        return sorted(os.path.join(holding, d) for d in os.listdir(holding))


class ScanTest(SplitTestCase):
    def test_finds_the_tv_and_leaves_the_movies(self):
        plan = self.scan()
        items = {i["id"]: i for i in plan["items"]}
        self.assertEqual({k for k, i in items.items() if i["status"] == "auto"}, AUTO_IDS)
        self.assertEqual({k for k, i in items.items() if i["status"] == "review"}, REVIEW_IDS)
        movie_tops = {rel.split("/")[0] for rel in MOVIE_FILES}
        self.assertFalse(movie_tops & set(items), "a movie was planned to move")
        self.assertFalse(os.path.exists(self.tv), "scan must not make the TV folder")
        bluey = items[BLUEY]
        self.assertEqual((bluey["kind"], bluey["show"], bluey["seasons"]),
                         ("season-folder", "Bluey (2018)", [2]))
        self.assertEqual(bluey["dst"], os.path.join(self.tv, "Bluey (2018)", BLUEY))
        self.assertEqual(items["Breaking Bad (2008)"]["kind"], "show-folder")
        self.assertEqual(items["Breaking Bad (2008)"]["dst"], os.path.join(self.tv, "Breaking Bad (2008)"))
        self.assertEqual(items["Friends"]["kind"], "show-folder")
        office = items["The.Office.US.S03E04.720p.HDTV.mkv"]
        self.assertEqual(office["kind"], "episode")
        self.assertEqual(sorted(m["src_rel"] for m in office["moves"]), [
            "The.Office.US.S03E04.720p.HDTV-thumb.jpg", "The.Office.US.S03E04.720p.HDTV.en.srt",
            "The.Office.US.S03E04.720p.HDTV.mkv", "The.Office.US.S03E04.720p.HDTV.nfo"])
        for key in ("src", "dst", "kind", "show", "reason", "size_bytes", "status"):
            self.assertIn(key, office)
        self.assertEqual(plan["summary"]["auto"], len(AUTO_IDS))

    def test_tv_folder_on_another_drive_is_refused(self):
        real = split._device_of

        def fake(path):
            return 999 if split.is_inside(path, self.tv) else real(path)
        with mock.patch.object(split, "_device_of", side_effect=fake):
            code, out, err = run_split("scan", self.movies, "--tv-dest", self.tv, "--out", self.report)
        self.assertEqual(code, 2)
        self.assertIn("same drive", out + err)
        self.assertFalse(os.path.exists(self.report))

    def test_tv_folder_inside_the_movie_folder_is_refused(self):
        code, out, err = run_split("scan", self.movies, "--tv-dest", os.path.join(self.movies, "TV"),
                                   "--out", self.report)
        self.assertEqual(code, 2)
        self.assertIn("inside the movie folder", out + err)


class RoundTripTest(SplitTestCase):
    def test_scan_apply_undo_puts_everything_back(self):
        before = _snapshot(self.base)
        self.scan()
        # Preview: nothing changes.
        code, out, _err = run_split("apply", self.report)
        self.assertEqual(code, 0)
        self.assertIn("Preview only", out)
        self.assertEqual(_snapshot(self.base), before)
        # Apply for real.
        code, out, err = run_split("apply", self.report, "--yes")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isfile(os.path.join(
            self.tv, "Bluey (2018)", BLUEY, "Bluey.2018.S02E01.1080p.WEBRip.x264-[YTS.MX].mp4")))
        self.assertTrue(os.path.isfile(os.path.join(
            self.tv, "Bluey (2018)", BLUEY, "Bluey.2018.S02E01.1080p.WEBRip.x264-[YTS.MX].en.srt")))
        self.assertTrue(os.path.isfile(os.path.join(
            self.tv, "Breaking Bad (2008)", "Season 2", "Breaking.Bad.S02E01.mkv")))
        self.assertTrue(os.path.isfile(os.path.join(self.tv, "Friends", "Season 1", "01 - The Pilot.avi")))
        for name in ("The.Office.US.S03E04.720p.HDTV.mkv", "The.Office.US.S03E04.720p.HDTV.en.srt",
                     "The.Office.US.S03E04.720p.HDTV.nfo", "The.Office.US.S03E04.720p.HDTV-thumb.jpg"):
            self.assertTrue(os.path.isfile(os.path.join(self.tv, "The Office US", name)), name)
            self.assertFalse(os.path.exists(os.path.join(self.movies, name)), name)
        self.assertTrue(os.path.isfile(os.path.join(
            self.tv, "The Daily Show", "the.daily.show.2024.03.15.guest.mkv")))
        left = set(os.listdir(self.movies))
        self.assertFalse(AUTO_IDS & left)
        self.assertEqual(REVIEW_IDS & left, REVIEW_IDS)     # "check" items stay
        for rel in MOVIE_FILES:                               # every movie untouched
            self.assertTrue(os.path.isfile(os.path.join(self.movies, *rel.split("/"))), rel)
        with open(os.path.join(self.report, split.RESULT_NAME), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertEqual(len(result["moved"]), len(AUTO_IDS))
        self.assertEqual(result["failed"], [])
        runs = self.run_dirs()
        self.assertEqual(len(runs), 1)
        self.assertTrue(runs[0].endswith(" split"))
        self.assertEqual(result["run_dir"], runs[0])
        journal = os.path.join(runs[0], split.JOURNAL_NAME)
        self.assertTrue(os.path.isfile(journal))
        # Undo preview changes nothing.
        after_apply = _snapshot(self.base)
        code, out, _err = run_split("undo", runs[0])
        self.assertEqual(code, 0)
        self.assertEqual(_snapshot(self.base), after_apply)
        # Undo: identical to the start (the TV folder the split made is gone again).
        code, out, err = run_split("undo", runs[0], "--yes")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(_snapshot(self.base), before)
        self.assertFalse(os.path.exists(self.tv))
        # Undo again: harmless.
        code, out, err = run_split("undo", runs[0], "--yes")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Nothing left to undo", out)
        self.assertEqual(_snapshot(self.base), before)

    def test_existing_tv_folder_is_kept_after_undo(self):
        os.makedirs(os.path.join(self.tv, "Bluey (2018)", "Season 01"))
        _make(self.tv, ["Bluey (2018)/Season 01/Bluey (2018) - s01e01.mp4"], start=500)
        before = _snapshot(self.base)
        plan = self.scan()
        items = {i["id"]: i for i in plan["items"]}
        self.assertEqual(items[BLUEY]["status"], "auto")
        self.assertEqual(run_split("apply", self.report, "--yes")[0], 0)
        self.assertTrue(os.path.isdir(os.path.join(self.tv, "Bluey (2018)", BLUEY)))
        self.assertEqual(run_split("undo", self.run_dirs()[0], "--yes")[0], 0)
        self.assertEqual(_snapshot(self.base), before)


class SafetyTest(SplitTestCase):
    def test_changed_folder_is_left_where_it_is(self):
        self.scan()
        with open(os.path.join(self.movies, BLUEY, "Bluey.2018.S02E02.1080p.WEBRip.x264-[YTS.MX].mp4"),
                  "ab") as fh:
            fh.write(b"more")
        code, out, err = run_split("apply", self.report, "--yes")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isdir(os.path.join(self.movies, BLUEY)))
        self.assertFalse(os.path.exists(os.path.join(self.tv, "Bluey (2018)", BLUEY)))
        self.assertTrue(os.path.isdir(os.path.join(self.tv, "Breaking Bad (2008)")))
        with open(os.path.join(self.report, split.RESULT_NAME), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertIn(BLUEY, {s["id"] for s in result["skipped"]})

    def test_change_right_before_the_move_is_caught(self):
        self.scan()
        real = split._check_item
        calls = {"n": 0}

        def check(item):
            if item["id"] == "Friends":
                calls["n"] += 1
                if calls["n"] == 2:     # the re-check just before the move
                    _make(self.movies, ["Friends/Season 1/03 - New.avi"], start=900)
            return real(item)
        with mock.patch.object(split, "_check_item", side_effect=check):
            code, out, err = run_split("apply", self.report, "--yes")
        self.assertEqual(code, 1, out + err)
        self.assertTrue(os.path.isdir(os.path.join(self.movies, "Friends")))
        self.assertFalse(os.path.exists(os.path.join(self.tv, "Friends")))

    def test_never_overwrites(self):
        self.scan()
        _make(self.tv, ["Breaking Bad (2008)/mine.txt"], start=700)
        code, out, err = run_split("apply", self.report, "--yes")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(os.listdir(os.path.join(self.tv, "Breaking Bad (2008)")), ["mine.txt"])
        self.assertTrue(os.path.isdir(os.path.join(self.movies, "Breaking Bad (2008)", "Season 1")))

    def test_exclusive_rename_refuses_an_empty_folder(self):
        os.makedirs(os.path.join(self.tmp, "a"))
        os.makedirs(os.path.join(self.tmp, "b"))
        with self.assertRaises(FileExistsError):
            split._rename_excl(os.path.join(self.tmp, "a"), os.path.join(self.tmp, "b"))
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "a")))

    def test_exclude_and_include(self):
        self.scan()
        exclude = os.path.join(self.tmp, "exclude.json")
        include = os.path.join(self.tmp, "include.json")
        with open(exclude, "w", encoding="utf-8") as fh:
            json.dump([os.path.join(self.movies, "Friends")], fh)
        with open(include, "w", encoding="utf-8") as fh:
            json.dump(["Lost 1x05.avi"], fh)
        code, out, err = run_split("apply", self.report, "--yes", "--exclude", exclude,
                                   "--include", include)
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isdir(os.path.join(self.movies, "Friends")))
        self.assertFalse(os.path.exists(os.path.join(self.movies, "Lost 1x05.avi")))
        self.assertTrue(os.path.isfile(os.path.join(self.tv, "Lost", "Lost 1x05.avi")))
        self.assertTrue(os.path.isdir(os.path.join(self.movies, "Mixed Stuff")))

    def test_undo_list_is_written_before_each_move(self):
        self.scan()
        real = split._rename_excl
        seen = []

        def rename(src, dst):
            runs = self.run_dirs()
            with open(os.path.join(runs[0], split.JOURNAL_NAME), encoding="utf-8") as fh:
                last = json.loads(fh.read().splitlines()[-1])
            seen.append((last["type"], last["src"] == src, last["dst"] == dst))
            return real(src, dst)
        with mock.patch.object(split, "_rename_excl", side_effect=rename):
            self.assertEqual(run_split("apply", self.report, "--yes")[0], 0)
        self.assertTrue(seen)
        self.assertTrue(all(s == ("intent", True, True) for s in seen), seen)

    def test_stops_after_20_failures_in_a_row(self):
        names = ["Show.Name.S01E{:02d}.mkv".format(n) for n in range(1, 26)]
        _make(self.movies, names, start=300)
        self.scan()
        before = _snapshot(self.base)

        def broken(src, dst):
            raise OSError(errno.EIO, "Input/output error")
        with mock.patch.object(split, "_rename_excl", side_effect=broken):
            code, out, err = run_split("apply", self.report, "--yes")
        self.assertEqual(code, 1)
        with open(os.path.join(self.report, split.RESULT_NAME), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertTrue(result["gave_up"])
        self.assertEqual(len(result["failed"]), split.MAX_FAILS_IN_A_ROW)
        self.assertEqual(result["moved"], [])
        self.assertIn("failures in a row", out + err)
        # Nothing moved; undo only removes the empty show folders the run made.
        self.assertEqual(run_split("undo", self.run_dirs()[0], "--yes")[0], 0)
        self.assertEqual(_snapshot(self.base), before)

    def test_tv_parser_only_ever_suggests(self):
        def fake(name):
            return {"season": 1, "episodes": [2], "show": "Whatever"}
        with mock.patch.dict(os.environ, {split.NO_TV_PARSER_ENV: "0"}), \
                mock.patch.object(split, "_TV_PARSER", fake):
            plan = self.scan()
            code, out, err = run_split("apply", self.report, "--yes")
        self.assertEqual(code, 0, out + err)
        items = {i["id"]: i for i in plan["items"]}
        for rel in MOVIE_FILES:
            top = rel.split("/")[0]
            if top in items:
                self.assertEqual(items[top]["status"], "review", top)
            self.assertTrue(os.path.isfile(os.path.join(self.movies, *rel.split("/"))), rel)


class JsonProgressTest(SplitTestCase):
    def _cli(self, *argv):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=PROJECT)
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.split"] + list(argv),
                              cwd=PROJECT, env=env, capture_output=True, text=True, timeout=120)
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        return proc, events

    def test_events_on_stdout_text_on_stderr(self):
        proc, events = self._cli("scan", self.movies, "--tv-dest", self.tv, "--out", self.report,
                                 "--json-progress")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stderr.strip())
        self.assertTrue(all(e.get("event") in ("phase", "progress", "log", "done") for e in events))
        done = events[-1]
        self.assertEqual((done["event"], done["command"], done["exit"]), ("done", "scan", 0))
        self.assertEqual(done["plan"], os.path.join(self.report, split.PLAN_NAME))
        self.assertEqual(done["summary"]["auto"], len(AUTO_IDS))
        proc, events = self._cli("apply", self.report, "--json-progress")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        done = events[-1]
        self.assertTrue(done["preview"])
        self.assertEqual({r["id"] for r in done["preview_items"]}, AUTO_IDS)
        for row in done["preview_items"]:
            for key in ("src", "dst", "reason", "category", "size_bytes"):
                self.assertIn(key, row)
        self.assertFalse(os.path.exists(self.tv))

    def test_error_event(self):
        proc, events = self._cli("scan", os.path.join(self.tmp, "missing"), "--tv-dest", self.tv,
                                 "--json-progress")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(events[-1]["event"], "error")
        self.assertIn("not found", events[-1]["message"])
        proc, events = self._cli("scan", "--json-progress")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(events[-1]["event"], "error")


if __name__ == "__main__":
    unittest.main()
