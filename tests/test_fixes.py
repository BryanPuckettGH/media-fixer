"""Tests for fixes.json (plexfixer.fixes) and the parts of plan / apply / tidy that use it.

Each test builds a small throw-away library in a temp folder, plans it with the
normal pipeline (fake ffprobe results) and a fixes.json, and checks the plan or
the drive.
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
import tempfile
import unittest

from plexfixer import apply as apply_mod
from plexfixer import cli
from plexfixer import fixes as fixes_mod
from plexfixer import probe as probe_mod
from plexfixer import tidy as tidy_mod
from plexfixer.models import Identity
from plexfixer.fsview import RealFS
from plexfixer.models import ProbeInfo, Settings, to_jsonable
from plexfixer.scan import scan_library

NOW = datetime.datetime(2026, 11, 9, 12, 0, 0)
RES = {"2160p": (3840, 1600), "1080p": (1920, 816), "720p": (1280, 544)}


def write(path, data=b"x" * 100):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def plan_with(lib, report_dir, fixes=None, resolutions=None, minutes=None, hdr=None):
    """Scan lib with fake ffprobe results, plan it with these fixes, write plan.json."""
    settings = Settings()
    scan = scan_library(RealFS(lib), settings)
    for unit in scan.units:
        res = next((v for k, v in (resolutions or {}).items() if unit.id.endswith(k)), None)
        length = next((v for k, v in (minutes or {}).items() if unit.id.endswith(k)), 95)
        quality = next((p.quality for p in (unit.parsed_folder, unit.parsed_file)
                        if p is not None and p.quality), None)
        width, height = res or RES.get(quality or "1080p", (1920, 816))
        tier, label = probe_mod.compute_tier(width, height)
        unit.probe = ProbeInfo(ok=True, width=width, height=height, duration_s=length * 60.0,
                               video_codec="h264", bit_rate=width * 2000, tier=tier,
                               tier_label=label,
                               hdr=next((v for k, v in (hdr or {}).items()
                                         if unit.id.endswith(k)), None))
    holding = os.path.join(os.path.dirname(lib), settings.holding_dirname)
    plan = cli.build_plan(scan, settings, holding, "2026-11-09T12:00:00", fixes=fixes)
    os.makedirs(report_dir, exist_ok=True)
    data = to_jsonable(plan)
    with open(os.path.join(report_dir, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return data, holding


def fixes_from(tmp, data):
    path = os.path.join(tmp, "fixes.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return fixes_mod.load_fixes(path)


class FixesTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-fixes-")
        self.lib = os.path.join(self.tmp, "share", "Movies")
        os.makedirs(self.lib)
        self.report = os.path.join(self.tmp, "report")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def video(self, rel, size):
        write(os.path.join(self.lib, rel), b"v" * size)

    def layout_of(self, plan, ending):
        return next(l for l in plan["layout"] if l["unit_id"].endswith(ending))

    def apply(self, yes=True):
        lines = []
        code = apply_mod.apply_plan(self.report, yes=yes, now=NOW, out=lines.append)
        return code, "\n".join(lines)


class LoadTests(FixesTestBase):
    def test_no_file_means_no_fixes(self):
        self.assertTrue(fixes_mod.load_fixes(None).empty)

    def test_broken_files_are_refused(self):
        for bad in ("[1, 2]", '{"movies": {"a": 1}}', '{"movies": [{"title": ""}]}',
                    '{"movies": [{"year": "2006"}]}', '{"collections": {"A": ""}}',
                    '{"to_holding": [{"why": "no path"}]}', "{not json"):
            path = os.path.join(self.tmp, "bad.json")
            with open(path, "w") as fh:
                fh.write(bad)
            with self.assertRaises(fixes_mod.FixesError, msg=bad):
                fixes_mod.load_fixes(path)

    def test_scan_refuses_a_broken_fixes_file_before_scanning(self):
        path = os.path.join(self.tmp, "bad.json")
        with open(path, "w") as fh:
            fh.write("{oops")
        args = cli.build_parser().parse_args(["scan", self.lib, "--fixes", path])
        with self.assertRaises(cli.UsageError):
            cli.load_fixes_for(args)

    def test_no_fixes_option_ignores_the_file(self):
        args = cli.build_parser().parse_args(["scan", self.lib, "--no-fixes"])
        self.assertTrue(cli.load_fixes_for(args, project_dir=self.tmp).empty)


class IdentityFixTests(FixesTestBase):
    def setUp(self):
        super().setUp()
        self.video("Cars (1979)/Cars (1979).mp4", 7001)
        self.video("Cars 2 (2011)/Cars 2 (2011).mp4", 7002)

    def test_wrong_movie_gets_the_name_from_the_fix(self):
        fixes = fixes_from(self.tmp, {
            "movies": [{"size": 7001, "title": "Cars", "year": 2006, "imdb": "tt0317219",
                        "collection": "Cars"},
                       {"size": 7002, "collection": "Cars"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        cars = self.layout_of(plan, "Cars (1979).mp4")
        self.assertEqual(cars["target_folder"], "Cars/Cars (2006) [1080p]")
        self.assertEqual(cars["target_video_names"], ["Cars (2006) [1080p].mp4"])
        ident = plan["identities"]["Cars (1979)/Cars (1979).mp4"]
        self.assertEqual((ident["key"], ident["source"], ident["confidence"]),
                         ("imdb:tt0317219", "fix", "high"))
        self.assertEqual(self.layout_of(plan, "Cars 2 (2011).mp4")["target_folder"],
                         "Cars/Cars 2 (2011) [1080p]")
        self.assertEqual(plan["summary"]["fixes"]["applied"]["movies"], 2)
        # tidy does not hold it back although its old name says 1979
        self.assertNotIn("Cars (1979)/Cars (1979).mp4", tidy_mod.tidy_skips(plan))

    def test_a_fix_still_finds_the_movie_after_a_rename(self):
        os.rename(os.path.join(self.lib, "Cars (1979)"), os.path.join(self.lib, "Cars (2006)"))
        os.rename(os.path.join(self.lib, "Cars (2006)", "Cars (1979).mp4"),
                  os.path.join(self.lib, "Cars (2006)", "Cars (2006).mp4"))
        fixes = fixes_from(self.tmp, {"movies": [{"size": 7001, "title": "Cars", "year": 2006}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertEqual(plan["identities"]["Cars (2006)/Cars (2006).mp4"]["source"], "fix")

    def test_unmatched_and_ambiguous_fixes_do_nothing_and_are_listed(self):
        self.video("Other (2001)/Other (2001).mp4", 7002)   # same size as Cars 2: ambiguous
        fixes = fixes_from(self.tmp, {"movies": [{"size": 1, "title": "Nope", "year": 2000},
                                                 {"size": 7002, "title": "Which", "year": 2000}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertEqual(len(plan["summary"]["fixes"]["not_found"]), 2)
        self.assertNotEqual(plan["identities"]["Cars 2 (2011)/Cars 2 (2011).mp4"]["title"],
                            "Which")

    def test_path_and_size_must_both_match(self):
        fixes = fixes_from(self.tmp, {"movies": [{"size": 7001, "path": "Cars 2 (2011)",
                                                  "title": "Wrong", "year": 2000}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertEqual(plan["summary"]["fixes"]["applied"]["movies"], 0)

    def test_leave_alone_reaches_tidy(self):
        fixes = fixes_from(self.tmp, {"leave_alone": [{"size": 7002, "why": "a TV episode"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertEqual(tidy_mod.tidy_skips(plan).get("Cars 2 (2011)/Cars 2 (2011).mp4"),
                         "a TV episode")


class CollectionFixTests(FixesTestBase):
    def test_series_are_merged_and_renamed(self):
        for rel, size in (("The Wolverine/The Wolverine (2013)/The Wolverine (2013).mp4", 11),
                          ("The Wolverine/Logan (2017)/Logan (2017).mp4", 12),
                          ("X-Men/X-Men (2000)/X-Men (2000).mp4", 13),
                          ("X-Men/X2 (2003)/X2 (2003).mp4", 14),
                          ("The Twilight/Twilight (2008)/Twilight (2008).mp4", 15),
                          ("The Twilight/New Moon (2009)/New Moon (2009).mp4", 16)):
            self.video(rel, size)
        fixes = fixes_from(self.tmp, {"collections": {"The Wolverine": "X-Men",
                                                      "The Twilight Collection":
                                                          "The Twilight Saga"}})
        plan, _ = plan_with(self.lib, self.report, fixes)
        folders = {l["target_folder"] for l in plan["layout"]}
        self.assertIn("X-Men/Logan (2017) [1080p]", folders)
        self.assertIn("X-Men/The Wolverine (2013) [1080p]", folders)
        self.assertIn("The Twilight Saga/Twilight (2008) [1080p]", folders)
        self.assertNotIn("The Wolverine", plan["collections"])


class RemoveFixTests(FixesTestBase):
    def test_review_repeat_is_approved(self):
        self.video("Tropic Thunder (2008) 2160p/Tropic Thunder (2008) 2160p.mkv", 9000)
        self.video("Tropic Thunder (2008) 1080p/Tropic Thunder (2008) 1080p.mp4", 5000)
        minutes = {"1080p.mp4": 121, "2160p.mkv": 107}
        plan, _ = plan_with(self.lib, self.report, minutes=minutes)
        group = plan["groups"][0]
        self.assertEqual(group["status"], "review")       # lengths differ: needs a look
        fixes = fixes_from(self.tmp, {"remove": [{"size": 5000, "keep_size": 9000,
                                                  "why": "4K only"}]})
        plan, _ = plan_with(self.lib, self.report, fixes, minutes=minutes)
        group = plan["groups"][0]
        self.assertEqual(group["status"], "auto")
        self.assertIn(fixes_mod.APPROVED_FLAG, group["flags"])
        op = next(o for o in plan["operations"] if o["op"] == "to_holding"
                  and o["category"] == "duplicate")
        self.assertEqual((op["src"], op["status"]), ("Tropic Thunder (2008) 1080p", "auto"))

    def test_new_group_for_two_editions_that_are_the_same_cut(self):
        self.video("Moneyball (2011) {edition-Remastered}/Moneyball (2011).mkv", 9100)
        self.video("Moneyball (2011) 720p/Moneyball (2011) 720p.mp4", 3100)
        self.video("Superbad (2007) {edition-Unrated}/Superbad (2007).mp4", 8100)
        self.video("Superbad (2007) 720p/Superbad (2007) 720p.mp4", 2100)
        fixes = fixes_from(self.tmp, {"remove": [{"size": 2100, "keep_size": 8100}]})
        plan, _ = plan_with(self.lib, self.report, fixes,
                            resolutions={"Moneyball (2011).mkv": RES["2160p"]})
        # "Remastered" is not an edition, so the two Moneyball copies are one movie anyway
        moneyball = [g for g in plan["groups"] if g["title"].startswith("Moneyball")]
        self.assertEqual(len(moneyball), 1)
        superbad = [g for g in plan["groups"] if g["title"].startswith("Superbad")]
        self.assertEqual(len(superbad), 1)
        self.assertEqual(superbad[0]["status"], "auto")
        removed = [m["unit_id"] for m in superbad[0]["members"] if m["action"] == "remove"]
        self.assertEqual(removed, ["Superbad (2007) 720p/Superbad (2007) 720p.mp4"])
        unrated = self.layout_of(plan, "Superbad (2007).mp4")
        self.assertEqual(unrated["target_folder"], "Superbad (2007) {edition-Unrated} [1080p]")

    def test_approved_copy_goes_with_its_subtitles_when_lengths_differ(self):
        self.video("Evil Dead (2013) 2160p/Evil Dead (2013) 2160p.mkv", 9000)
        self.video("Evil Dead (2013) 1080p/Evil Dead (2013) 1080p.mp4", 5000)
        write(os.path.join(self.lib, "Evil Dead (2013) 1080p", "Evil Dead (2013) 1080p.en.srt"),
              b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        minutes = {"1080p.mp4": 91, "2160p.mkv": 96}
        plan_with(self.lib, self.report, minutes=minutes)
        code, text = self.apply(yes=False)
        self.assertIn(" 0  duplicate copies", text)        # without approval it stays
        fixes = fixes_from(self.tmp, {"remove": [{"size": 5000, "keep_size": 9000}]})
        plan_with(self.lib, self.report, fixes, minutes=minutes)
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Evil Dead (2013) 1080p")))
        kept = os.listdir(os.path.join(self.lib, "Evil Dead (2013) 2160p"))
        self.assertEqual(kept, ["Evil Dead (2013) 2160p.mkv"])   # no unsynced subtitle copied
        run = os.path.join(self.tmp, "share", Settings().holding_dirname)
        found = [f for d, _s, fs in os.walk(run) for f in fs if f.endswith(".srt")]
        self.assertEqual(found, ["Evil Dead (2013) 1080p.en.srt"])

    def test_approved_copy_of_the_same_length_still_has_its_subtitles_copied(self):
        self.video("Fast Five (2011) {edition-Extended}/Fast Five (2011).mkv", 9000)
        self.video("Fast Five (2011) 1080p/Fast Five (2011) 1080p.mp4", 5000)
        write(os.path.join(self.lib, "Fast Five (2011) 1080p", "Fast Five (2011) 1080p.en.srt"),
              b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        fixes = fixes_from(self.tmp, {"remove": [{"size": 5000, "keep_size": 9000}]})
        plan_with(self.lib, self.report, fixes, minutes={"1080p.mp4": 130, "(2011).mkv": 131},
                  resolutions={"(2011).mkv": RES["2160p"]})
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        kept = sorted(os.listdir(os.path.join(self.lib, "Fast Five (2011) {edition-Extended}")))
        self.assertEqual(len(kept), 2)
        self.assertTrue(any(k.endswith(".srt") for k in kept))


class LeftoverTests(FixesTestBase):
    def test_folder_with_no_movie_goes_to_holding_as_one(self):
        self.video("X-Men/X-Men (2000)/X-Men (2000).mp4", 4000)
        self.video("X-Men/X2 (2003)/X2 (2003).mp4", 4001)
        left = os.path.join(self.lib, "X-Men", "X.Men.Apocalypse.2016.1080p.HDTC.AAC.x264-ETRG")
        write(os.path.join(left, "X.Men.Apocalypse.2016.1080p.HDTC.sample.mp4"), b"s" * 300)
        write(os.path.join(left, "ETRG.nfo"), b"n" * 20)
        write(os.path.join(left, "ETRG-poster.jpg"), b"p" * 20)
        write(os.path.join(left, "Subs", "English.srt"), b"t" * 20)
        partial = os.path.join(self.lib, "Sisterhood.2008.720p")
        write(os.path.join(partial, "Sisterhood.2008.720p.mkv.part"), b"m" * 500)
        write(os.path.join(partial, "Sisterhood.2008.720p.nfo"), b"n" * 20)
        pic = os.path.join(self.lib, "Terminator Genisys (2015) [2160p]")
        write(os.path.join(pic, "www.YTS.MX.jpg.part"), b"j" * 30)
        plan, _ = plan_with(self.lib, self.report)
        leftovers = sorted(o["src"] for o in plan["operations"] if o["category"] == "leftover")
        self.assertEqual(leftovers, ["Terminator Genisys (2015) [2160p]",
                                     "X-Men/X.Men.Apocalypse.2016.1080p.HDTC.AAC.x264-ETRG"])
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        self.assertFalse(os.path.exists(left))
        self.assertTrue(os.path.exists(partial))           # an unfinished movie download stays
        self.assertTrue(os.path.exists(os.path.join(self.lib, "X-Men", "X2 (2003)")))

    def test_fix_sends_a_folder_with_plex_versions_to_holding(self):
        self.video("21 & Over (2013)/21 & Over (2013).mp4", 6000)
        pv = os.path.join(self.lib, "21 & Over (2013) 720p", "Plex Versions", "Custom_ TV")
        write(os.path.join(pv, "21 & Over (2013).mp4"), b"o" * 800)
        write(os.path.join(pv, "21 & Over (2013).11592.srt"), b"t" * 40)
        fixes = fixes_from(self.tmp, {"to_holding": [{"path": "21 & Over (2013) 720p",
                                                      "why": "Plex's own copy"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        op = next(o for o in plan["operations"] if o["category"] == "leftover")
        self.assertEqual((op["src"], op["status"], op["size_bytes"]),
                         ("21 & Over (2013) 720p", "auto", 840))
        # a file inside Plex Versions that changed after the scan stops the move
        write(os.path.join(pv, "21 & Over (2013).11592.srt"), b"t" * 41)
        code, text = self.apply()
        self.assertTrue(os.path.exists(os.path.join(self.lib, "21 & Over (2013) 720p")))
        self.assertIn("changed since the scan", text)
        write(os.path.join(pv, "21 & Over (2013).11592.srt"), b"t" * 40)
        plan_with(self.lib, self.report, fixes)
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "21 & Over (2013) 720p")))
        self.assertTrue(os.path.exists(os.path.join(self.lib, "21 & Over (2013)")))

    def test_fix_never_sends_a_folder_with_a_kept_movie_to_holding(self):
        self.video("Keep (2001)/Keep (2001).mp4", 6000)
        fixes = fixes_from(self.tmp, {"to_holding": [{"path": "Keep (2001)"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertFalse([o for o in plan["operations"] if o["category"] == "leftover"])


class ReviewFindingTests(FixesTestBase):
    """One test per problem the review of 2026-11-09 found."""

    def test_unreadable_subfolder_stops_a_leftover_move(self):
        old = os.path.join(self.lib, "Old Stuff")
        write(os.path.join(old, "poster.jpg"), b"p" * 20)
        locked = os.path.join(old, "Locked")
        write(os.path.join(locked, "Ronin (1998)", "Ronin (1998).mkv"), b"v" * 500)
        os.chmod(locked, 0)
        try:
            plan, _ = plan_with(self.lib, self.report)
            self.assertFalse([o for o in plan["operations"] if o["category"] == "leftover"])
            skipped = {d["relpath"]: d["reason"] for d in plan["scan"]["skipped_dirs"]}
            self.assertIn("Old Stuff/Locked", skipped)
            # and the clean-up itself refuses a folder with an unreadable folder inside
            problem, _size = apply_mod._check_folder(
                old, "Old Stuff", {"Old Stuff/poster.jpg": {"size": 20, "mtime": 0}})
            self.assertIn("could not be read", problem)
        finally:
            os.chmod(locked, 0o755)

    def test_one_approval_does_not_reach_other_copies_of_the_group(self):
        self.video("Tropic Thunder (2008) 2160p/Tropic Thunder (2008) 2160p.mkv", 9000)
        self.video("Tropic Thunder (2008) 1080p/Tropic Thunder (2008) 1080p.mp4", 5000)
        self.video("Tropic Thunder (2008) 720p/Tropic Thunder (2008) 720p.mp4", 3000)
        minutes = {"1080p.mp4": 121, "2160p.mkv": 107, "720p.mp4": 107}
        fixes = fixes_from(self.tmp, {"remove": [{"size": 3000, "keep_size": 9000}]})
        plan, _ = plan_with(self.lib, self.report, fixes, minutes=minutes)
        ops = {o["src"]: o["status"] for o in plan["operations"] if o["category"] == "duplicate"}
        self.assertEqual(ops.get("Tropic Thunder (2008) 720p"), "auto")
        self.assertNotEqual(ops.get("Tropic Thunder (2008) 1080p"), "auto")
        approved = [m["unit_id"] for g in plan["groups"] if "approved" in g["flags"]
                    for m in g["members"] if m["action"] == "remove"]
        self.assertEqual(approved, ["Tropic Thunder (2008) 720p/Tropic Thunder (2008) 720p.mp4"])

    def test_chains_are_followed_and_a_kept_copy_is_never_removed(self):
        self.video("A (2001)/A (2001).mkv", 1001)
        self.video("B (2001)/B (2001).mkv", 1002)
        self.video("C (2001)/C (2001).mkv", 1003)
        fixes = fixes_from(self.tmp, {"remove": [{"size": 1002, "keep_size": 1001},
                                                 {"size": 1001, "keep_size": 1003}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        gone = sorted(o["src"] for o in plan["operations"] if o["category"] == "duplicate")
        self.assertEqual(gone, ["A (2001)", "B (2001)"])
        self.assertEqual(plan["summary"]["fixes"]["applied"]["removals"], 2)
        self.assertEqual(plan["summary"]["fixes"]["not_found"], [])

    def test_a_copy_the_user_keeps_is_not_removed_by_another_group(self):
        self.video("Heat (1995) 2160p/Heat (1995) 2160p.mkv", 9000)
        self.video("Heat (1995) 1080p/Heat (1995) 1080p.mp4", 5000)
        self.video("Unsorted/heat copy.mkv", 4000)
        fixes = fixes_from(self.tmp, {"remove": [{"size": 4000, "keep_size": 5000}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        gone = sorted(o["src"] for o in plan["operations"] if o["category"] == "duplicate")
        self.assertNotIn("Heat (1995) 1080p", gone)

    def test_a_name_fix_wins_over_another_copy_of_the_same_film(self):
        self.video("Shrek 4 (2010) 1080p/Shrek 4 (2010) 1080p.mp4", 9000)
        self.video("Shrek (2010) 720p/Shrek (2010) 720p.mp4", 3000)
        with open(os.path.join(self.lib, "Shrek (2010) 720p", "Shrek (2010) 720p.nfo"), "w") as fh:
            fh.write("<movie><title>Shrek: The Final Chapter</title><year>2010</year>"
                     "<id>tt0892791</id><uniqueid type=\"imdb\">tt0892791</uniqueid></movie>")
        fixes = fixes_from(self.tmp, {"movies": [{"size": 9000, "title": "Shrek Forever After",
                                                  "year": 2010, "imdb": "tt0892791"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        # one movie, two copies: the hand-checked name is used for both
        self.assertEqual(self.layout_of(plan, "1080p.mp4")["target_folder"],
                         "Shrek Forever After (2010) [1080p]")

    def test_a_hand_picked_folder_that_holds_a_removed_copy_is_not_held_twice(self):
        self.video("Box/Heat (1995) 1080p/Heat (1995) 1080p.mp4", 5000)
        self.video("Heat (1995) 2160p/Heat (1995) 2160p.mkv", 9000)
        write(os.path.join(self.lib, "Box", "notes.nfo"), b"n" * 9)
        fixes = fixes_from(self.tmp, {"remove": [{"size": 5000, "keep_size": 9000}],
                                      "to_holding": [{"path": "Box"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        holds = sorted(o["src"] for o in plan["operations"] if o["op"] == "to_holding")
        self.assertEqual(holds, ["Box/Heat (1995) 1080p"])
        self.assertEqual(plan["summary"]["fixes"]["not_found"], ["to holding: Box"])

    def test_old_wrong_name_of_a_fixed_copy_does_not_group_it_with_that_film(self):
        self.video("Dune (1984)/Dune (1984).mkv", 9000)
        self.video("Dune (1984) 720p/Dune (1984) 720p.mkv", 3000)
        fixes = fixes_from(self.tmp, {"movies": [{"size": 9000, "title": "Dune", "year": 2021,
                                                  "imdb": "tt1160419"}]})
        plan, _ = plan_with(self.lib, self.report, fixes,
                            resolutions={"Dune (1984).mkv": RES["2160p"]})
        self.assertFalse([g for g in plan["groups"] if g["kind"] == "duplicate"])
        self.assertEqual(self.layout_of(plan, "Dune (1984).mkv")["target_folder"],
                         "Dune (2021) [4K]")

    def test_a_fix_that_does_not_name_the_movie_keeps_the_year_check(self):
        self.video("Gladiator (2000)/Gladiator (2000).mkv", 9000)
        with open(os.path.join(self.lib, "Gladiator (2000)", "Gladiator (2000).nfo"), "w") as fh:
            fh.write("<movie><title>Gladiator</title><year>1992</year>"
                     "<id>tt0104346</id><uniqueid type=\"imdb\">tt0104346</uniqueid></movie>")
        fixes = fixes_from(self.tmp, {"movies": [{"size": 9000, "edition": "Extended"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertIn("Gladiator (2000)/Gladiator (2000).mkv", tidy_mod.tidy_skips(plan))

    def test_tmdb_number_stays_for_the_same_film(self):
        ident = fixes_mod._fixed_identity(
            fixes_mod.Identity(key="imdb:tt1049413", title="Up", year=2009, imdb_id="tt1049413",
                               tmdb_id=14160, source="nfo", confidence="high"),
            {"title": "Up", "year": 2009, "imdb": "tt1049413", "collection": "Pixar"}, None)
        self.assertEqual(ident.tmdb_id, 14160)
        other = fixes_mod._fixed_identity(
            fixes_mod.Identity(key="imdb:tt9", title="Cars", year=1979, imdb_id="tt9",
                               tmdb_id=99, source="nfo", confidence="high"),
            {"title": "Cars", "year": 2006, "imdb": "tt0317219"}, None)
        self.assertIsNone(other.tmdb_id)

    def test_accents_spelled_either_way_match(self):
        import unicodedata
        name = unicodedata.normalize("NFD", "Amélie (2001) 720p")
        pv = os.path.join(self.lib, name, "Plex Versions", "TV")
        write(os.path.join(pv, "a.mp4"), b"o" * 50)
        write(os.path.join(self.lib, "Amélie (2001)", "Amélie (2001).mkv"), b"v" * 600)
        fixes = fixes_from(self.tmp, {"to_holding": [{"path": unicodedata.normalize(
            "NFC", "Amélie (2001) 720p")}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertEqual(len([o for o in plan["operations"] if o["category"] == "leftover"]), 1)
        self.assertEqual(plan["summary"]["fixes"]["not_found"], [])

    def test_collection_rename_by_folder_name_and_unused_renames_are_listed(self):
        self.video("Scary Movie [Quadrilogy]/Scary Movie (2000)/Scary Movie (2000).mp4", 11)
        self.video("Scary Movie [Quadrilogy]/Scary Movie 2 (2001)/Scary Movie 2 (2001).mp4", 12)
        fixes = fixes_from(self.tmp, {"collections": {"Scary Movie [Quadrilogy]": "Scary Movies",
                                                      "Nothing Here": "Other"}})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertIn("Scary Movies", plan["collections"])
        self.assertEqual(plan["summary"]["fixes"]["not_found"], ["collection: Nothing Here"])

    def test_big_files_in_a_samples_folder_are_not_leftovers(self):
        big = Settings().sample_max_bytes + 1
        path = os.path.join(self.lib, "Short Film Samples", "Big Movie (2019)", "Big.Movie.mkv")
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as fh:
            fh.truncate(big)
        plan, _ = plan_with(self.lib, self.report)
        self.assertFalse([o for o in plan["operations"] if o["category"] == "leftover"])

    def test_nothing_inside_an_unfinished_download_is_a_leftover(self):
        write(os.path.join(self.lib, "Heat (1995) 1080p", "Heat.1995.1080p.mkv.part"), b"m" * 99)
        write(os.path.join(self.lib, "Heat (1995) 1080p", "Sample", "heat-sample.mkv"), b"s" * 9)
        fixes = fixes_from(self.tmp, {"to_holding": [{"path": "Heat (1995) 1080p"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertFalse([o for o in plan["operations"] if o["op"] == "to_holding"
                          and o["category"] == "leftover"])
        self.assertEqual(plan["summary"]["fixes"]["not_found"], ["to holding: Heat (1995) 1080p"])

    def test_quality_tag_stays_when_the_video_cannot_be_checked(self):
        from plexfixer import organize
        self.video("Dune (2021) [4K HDR]/Dune (2021) [4K HDR].mkv", 9000)
        self.video("Old Film (1950) [SD]/Old Film (1950) [SD].avi", 800)
        scan = scan_library(RealFS(self.lib), Settings())
        tags = {u.id.split("/")[0]: organize.quality_tag(u) for u in scan.units}   # no probe
        self.assertEqual(tags, {"Dune (2021) [4K HDR]": "4K HDR", "Old Film (1950) [SD]": "SD"})

    def test_short_and_long_edition_words_are_the_same_edition(self):
        from plexfixer import decide, names
        self.assertEqual(decide._edition_key("Special Edition"), decide._edition_key("Special"))
        self.assertEqual(names.edition_label("Special Edition", "Special Forces"), "Special")
        self.assertIsNone(names.edition_label("Uncut", "South Park - Bigger, Longer & Uncut"))

    def test_a_very_long_edition_never_replaces_the_title(self):
        from plexfixer import organize
        name = organize.movie_folder_name(
            "The Lord of the Rings - The Fellowship of the Ring", 2001,
            "Extended Edition with director commentary and cast commentary and more " * 2,
            None, "4K HDR")
        self.assertTrue(name.startswith("The Lord of the Rings"), name)
        self.assertTrue(name.endswith("[4K HDR]"), name)
        self.assertEqual(name.count("{"), name.count("}"))


class SeriesFolderTests(FixesTestBase):
    def test_a_series_folder_with_only_its_pictures_left_is_not_a_leftover(self):
        lk = os.path.join(self.lib, "The Lion King")
        write(os.path.join(lk, "poster.jpg"), b"p" * 30)
        write(os.path.join(lk, "fanart.jpg"), b"f" * 30)
        self.video("The Lion King (1994) 1080p/The Lion King (1994) 1080p.mp4", 5000)
        self.video("The Lion King 2 (1998) 1080p/The Lion King 2 (1998) 1080p.mp4", 5001)
        fixes = fixes_from(self.tmp, {"movies": [{"size": 5000, "collection": "The Lion King"},
                                                 {"size": 5001, "collection": "The Lion King"}]})
        plan, _ = plan_with(self.lib, self.report, fixes)
        self.assertFalse([o for o in plan["operations"] if o["category"] == "leftover"])
        self.assertEqual(self.layout_of(plan, "(1994) 1080p.mp4")["target_folder"],
                         "The Lion King/The Lion King (1994) [1080p]")


if __name__ == "__main__":
    unittest.main()
