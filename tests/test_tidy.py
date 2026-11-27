"""Tests for plexfixer.tidy: stage 2 renames to the tidy Plex names, and their undo.

Each test builds a small throw-away library, makes a real plan for it with the
normal pipeline (fake ffprobe results, like test_apply), and checks the drive
before and after.
"""
from __future__ import annotations

import datetime
import io
import json
import os
import shutil
import tempfile
import unicodedata
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from plexfixer import apply as apply_mod
from plexfixer import cli
from plexfixer import tidy as tidy_mod

from tests.test_apply import KFP3_NFO, make_plan, quiet, snapshot, write

NOW = datetime.datetime(2026, 11, 8, 23, 0, 0)
# A folder that already has its tidy Plex name (make_plan's fake video check says 1080p).
TIDY_GD = "The Good Dinosaur (2015) [1080p]"
# On the SMB share the "never replace" rename is not available: check, then os.rename.
NETWORK_RENAME = mock.patch.object(tidy_mod, "_EXCL", False)

STEP_UP_NFO = (b'<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>Step Up</title>'
               b'<year>2006</year><uniqueid type="imdb" default="true">tt0462590</uniqueid>'
               b'<runtime>103</runtime></movie>\n')


def build_library(base):
    lib = os.path.join(base, "share", "Movies")
    with open(KFP3_NFO, "rb") as fh:
        nfo = fh.read()
    kfp = os.path.join(lib, "Kung Fu Panda 3 (2016) 720p")
    write(os.path.join(kfp, "Kung Fu Panda 3 (2016) 720p.mp4"), b"v" * 3000)
    write(os.path.join(kfp, "Kung Fu Panda 3 (2016) 720p.nfo"), nfo)
    write(os.path.join(kfp, "Kung Fu Panda 3 (2016) 720p-poster.jpg"), b"p" * 50)
    alien = os.path.join(lib, "Alien (1979) [1080p] [BluRay] [YTS.MX]")
    write(os.path.join(alien, "Alien.1979.1080p.BluRay.x264-[YTS.MX].mkv"), b"a" * 4000)
    write(os.path.join(alien, "Subs", "English.srt"), b"s" * 40)
    write(os.path.join(alien, ".DS_Store"), b"d" * 10)
    hp = os.path.join(lib, "Harry Potter ")      # trailing space, like the real library
    write(os.path.join(hp, "Harry Potter and the Chamber of Secrets (2002) 1080p",
                       "Harry Potter and the Chamber of Secrets (2002) 1080p.mp4"), b"c" * 3100)
    write(os.path.join(hp, "Harry Potter and the Goblet of Fire (2005) 1080p",
                       "Harry Potter and the Goblet of Fire (2005) 1080p.mp4"), b"g" * 3200)
    step = os.path.join(lib, "Step Up (2010) 720p")
    write(os.path.join(step, "Step Up (2010) 720p.mp4"), b"u" * 2500)
    write(os.path.join(step, "Step Up (2010) 720p.nfo"), STEP_UP_NFO)
    write(os.path.join(lib, "Pending Files", "notes.txt"), b"n" * 5)
    return lib


class TidyTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-tidy-")
        self.lib = build_library(self.tmp)
        self.report = os.path.join(self.tmp, "report")
        self.holding = make_plan(self.lib, self.report)
        self.before = snapshot(self.lib)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def tidy(self, yes=True, **kw):
        lines, out = quiet()
        code = tidy_mod.tidy_plan(self.report, yes=yes, now=NOW, out=out, **kw)
        return code, "\n".join(lines)

    def undo(self, yes=True, run=None):
        lines, out = quiet()
        code = tidy_mod.undo_tidy(run or self.run_dir(), yes=yes, out=out)
        return code, "\n".join(lines)

    def run_dir(self):
        runs = sorted(d for d in os.listdir(self.holding) if d.endswith(" tidy")
                      or " tidy (" in d)
        return os.path.join(self.holding, runs[-1])

    def exists(self, rel):
        return os.path.lexists(os.path.join(self.lib, *rel.split("/")))

    def journal_lines(self):
        with open(os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    # The new names come from the plan (they carry the quality tag of the video check, e.g.
    # "Alien (1979) [1080p]"). Read fresh each time: some tests make a new plan.
    def plan(self):
        with open(os.path.join(self.report, "plan.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def layout(self, name):
        """The plan's layout entry of the one movie whose id contains name."""
        items = [l for l in self.plan()["layout"]
                 if name in unicodedata.normalize("NFC", l["unit_id"])]
        self.assertEqual(len(items), 1, name)
        return items[0]

    def new_folder(self, name):
        return self.layout(name)["target_folder"]

    def new_video(self, name):
        item = self.layout(name)
        return item["target_folder"] + "/" + item["target_video_names"][0]

    def assert_already_tidy(self, name):
        """The movie's folder already has its new name (so the test really is about it)."""
        item = self.layout(name)
        self.assertEqual(item["target_folder"], item["current_folder"])


class TidyTests(TidyTestBase):
    def test_dry_run_changes_nothing(self):
        code, text = self.tidy(yes=False)
        self.assertEqual(code, 0)
        self.assertEqual(snapshot(self.lib), self.before)
        self.assertFalse(os.path.exists(self.holding))
        self.assertIn("movies get tidy names", text)
        self.assertIn("Step Up (2010) 720p", text)       # keeps its name (year differs)

    def test_tidy_renames_into_plex_names_and_collections(self):
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        alien = self.new_video("Alien")
        self.assertTrue(self.exists(alien))
        self.assertTrue(self.exists(os.path.splitext(alien)[0] + ".en.srt"))
        self.assertFalse(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]"))
        self.assertTrue(self.exists(self.new_video("Kung Fu Panda")))
        self.assertTrue(self.exists(self.new_folder("Kung Fu Panda") + "/poster.jpg"))
        goblet = self.new_video("Goblet of Fire")
        self.assertTrue(goblet.startswith("Harry Potter/Harry Potter and the Goblet of Fire (2005)"))
        self.assertTrue(self.exists(goblet))
        self.assertFalse(self.exists("Harry Potter "))
        # Not sure about Step Up (name says 2010, the .nfo says 2006): left alone.
        self.assertTrue(self.exists("Step Up (2010) 720p/Step Up (2010) 720p.mp4"))
        self.assertTrue(self.exists("Pending Files/notes.txt"))
        # The .DS_Store went to the run folder, not away.
        parked = os.path.join(self.run_dir(), tidy_mod.SYSTEM_DIR,
                              "Alien (1979) [1080p] [BluRay] [YTS.MX]", ".DS_Store")
        self.assertTrue(os.path.isfile(parked))
        self.assertIn("1 movies keep their names because Plex Fixer is not sure", text)

    def test_undo_puts_everything_back_exactly(self):
        self.tidy()
        self.assertNotEqual(snapshot(self.lib), self.before)
        code, text = self.undo(yes=False)
        self.assertEqual(code, 0, text)
        self.assertNotEqual(snapshot(self.lib), self.before)     # dry run
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), self.before)

    def test_second_undo_is_harmless(self):
        self.tidy()
        self.undo()
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), self.before)
        self.assertIn("0 files can get their old names back", text)

    def test_cli_undo_finds_a_tidy_run(self):
        self.tidy()
        with redirect_stdout(io.StringIO()) as so, redirect_stderr(io.StringIO()):
            code = cli.main(["undo", self.run_dir(), "--yes"])
        self.assertEqual(code, 0, so.getvalue())
        self.assertEqual(snapshot(self.lib), self.before)

    def test_something_at_the_new_name_is_never_overwritten(self):
        folder, video = self.new_folder("Alien"), self.new_video("Alien")
        write(os.path.join(self.lib, *video.split("/")), b"other" * 3)
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        with open(os.path.join(self.lib, *video.split("/")), "rb") as fh:
            self.assertEqual(fh.read(), b"other" * 3)
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/"
                                    "Alien.1979.1080p.BluRay.x264-[YTS.MX].mkv"))
        # The whole movie keeps its names, subtitles too.
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/Subs/English.srt"))
        self.assertIn("a folder named {} is already there".format(folder), text)
        self.undo()
        # The folder that was there before is not removed by undo.
        self.assertTrue(self.exists(video))
        os.remove(os.path.join(self.lib, *video.split("/")))
        os.rmdir(os.path.join(self.lib, folder))
        self.assertEqual(snapshot(self.lib), self.before)

    def test_file_at_a_new_name_in_an_existing_folder_is_never_overwritten(self):
        plan = self.plan()
        sel = tidy_mod.select_steps(plan, tidy_mod.tidy_skips(plan))
        checker = tidy_mod._Checker(self.lib, sel, apply_mod.build_index(plan))
        uid, steps = next((u, s) for u, s in sel.units if u.startswith("Kung"))
        sel.plan_mkdirs.clear()                     # as if the folder was meant to be there
        write(os.path.join(self.lib, sel.targets[uid], "poster.jpg"), b"mine")
        self.assertIn("something is already at the new name", checker.unit_problem(steps))

    def test_a_file_changed_since_the_scan_is_left_alone(self):
        path = os.path.join(self.lib, "Kung Fu Panda 3 (2016) 720p",
                            "Kung Fu Panda 3 (2016) 720p.mp4")
        write(path, b"v" * 3001)
        code, text = self.tidy()
        self.assertTrue(os.path.exists(path))
        self.assertIn("changed since the scan", text)
        # The whole movie keeps its names: the .nfo and poster stay with the video.
        self.assertTrue(self.exists("Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p.nfo"))
        self.assertTrue(self.exists("Kung Fu Panda 3 (2016) 720p/"
                                    "Kung Fu Panda 3 (2016) 720p-poster.jpg"))
        new = self.new_folder("Kung Fu Panda")
        self.assertFalse(self.exists(new))
        self.undo()
        self.assertFalse(self.exists(new))

    def test_limit_tidies_only_that_many_movies(self):
        code, text = self.tidy(limit=1)
        self.assertEqual(code, 0, text)
        moves = [r for r in self.journal_lines() if r.get("type") == "intent"
                 and r["action"] == "move"]
        self.assertEqual(len({r["unit"] for r in moves}), 1)
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_leave_alone_list_is_respected(self):
        alien = self.layout("Alien")["unit_id"]
        path = os.path.join(self.tmp, "leave.json")
        with open(path, "w") as fh:
            json.dump([alien], fh)
        self.tidy(leave_alone=path)
        self.assertTrue(self.exists(alien))
        self.assertFalse(self.exists(self.new_folder("Alien")))
        self.assertTrue(self.exists(self.new_video("Kung Fu Panda")))

    def test_undo_after_a_crash_without_done_lines(self):
        self.tidy()
        path = os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL)
        with open(path, encoding="utf-8") as fh:
            lines = [l for l in fh if '"type": "done"' not in l]
        # Plus an intent whose rename never happened.
        lines.append(json.dumps({"type": "intent", "i": 9999, "action": "move",
                                 "rel": "Pending Files/notes.txt", "dst": "Pending/notes.txt",
                                 "size": 5}) + "\n")
        with open(path, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), self.before)

    def test_a_rename_whose_reply_was_lost_counts_and_is_undone(self):
        real = os.rename
        calls = {"n": 0}

        def flaky(src, dst):
            real(src, dst)
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError(60, "Operation timed out")
        with NETWORK_RENAME, mock.patch("plexfixer.tidy.os.rename", side_effect=flaky):
            code, text = self.tidy()
        self.assertEqual(calls["n"] > 2, True)
        self.assertEqual(code, 0, text)
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_a_failed_rename_is_reported_and_the_rest_continues(self):
        real = os.rename

        def failing(src, dst):
            if src.endswith("English.srt"):
                raise OSError(13, "Permission denied")
            real(src, dst)
        with NETWORK_RENAME, mock.patch("plexfixer.tidy.os.rename", side_effect=failing):
            code, text = self.tidy()
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertIn("could not be done", text)
        self.assertTrue(self.exists(self.new_video("Kung Fu Panda")))
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/Subs/English.srt"))
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_new_folder_with_a_new_file_stays_on_undo(self):
        self.tidy()
        folder = self.new_folder("Alien")
        self.assertTrue(self.exists(folder))
        write(os.path.join(self.lib, folder, "mine.txt"), b"m")
        code, text = self.undo()
        self.assertTrue(self.exists(folder + "/mine.txt"))
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/"
                                    "Alien.1979.1080p.BluRay.x264-[YTS.MX].mkv"))
        self.assertIn("were not empty", text)

    def test_file_back_at_old_name_is_not_overwritten_by_undo(self):
        self.tidy()
        old = os.path.join(self.lib, "Kung Fu Panda 3 (2016) 720p",
                           "Kung Fu Panda 3 (2016) 720p.mp4")
        write(old, b"new")
        code, text = self.undo()
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        with open(old, "rb") as fh:
            self.assertEqual(fh.read(), b"new")
        self.assertTrue(self.exists(self.new_video("Kung Fu Panda")))
        self.assertIn("something is back at the old name", text)

    def test_stage1_undo_is_not_confused_by_a_tidy_run(self):
        self.tidy()
        # A stage-1 run next to it: its undo still reads only its own list.
        lines, out = quiet()
        apply_mod.apply_plan(self.report, yes=False, now=NOW, out=out)
        os.makedirs(os.path.join(self.holding, "2026-11-09_00-00-00 cleanup"))
        with open(os.path.join(self.holding, "2026-11-09_00-00-00 cleanup",
                               apply_mod.JOURNAL_NAME), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "header", "library": self.lib,
                                 "created_at": "2026-11-09T00:00:00"}) + "\n")
        lines, out = quiet()
        code = apply_mod.undo_run(os.path.join(self.holding, "2026-11-09_00-00-00 cleanup"),
                                  yes=False, out=out)
        self.assertEqual(code, 0, "\n".join(lines))

    # --- the drive not answering, or answering late -------------------------------

    def _probe_fails(self, times):
        """Patch _probe so that, once armed, it answers "unknown" `times` times."""
        real = tidy_mod._probe
        state = {"left": 0}

        def probe(path):
            if state["left"] > 0:
                state["left"] -= 1
                return tidy_mod.UNKNOWN, None
            return real(path)
        return state, mock.patch.object(tidy_mod, "_probe", side_effect=probe)

    def test_rename_that_happened_but_could_not_be_checked_is_undone(self):
        real = os.rename
        armed, patcher = self._probe_fails(0)

        def flaky(src, dst):
            real(src, dst)
            if src.endswith(".mkv"):
                armed["left"] = 2              # the checks right after also get no answer
                raise OSError(60, "Operation timed out")
        with NETWORK_RENAME, patcher, mock.patch("plexfixer.tidy.os.rename", side_effect=flaky):
            code, text = self.tidy()
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertIn("no clear answer from the drive", text)
        self.assertTrue(self.exists(self.new_video("Alien")))
        recs = self.journal_lines()
        mkv = next(r["i"] for r in recs if r.get("type") == "intent"
                   and r.get("action") == "move" and r["dst"].endswith(".mkv"))
        closed = {r.get("type") for r in recs if r.get("i") == mkv and r.get("type") != "intent"}
        self.assertEqual(closed, set())          # left open: undo checks the drive itself
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), self.before)

    def test_folder_made_but_reply_lost_is_removed_by_undo(self):
        real = os.mkdir

        def flaky(path, *a, **kw):
            real(path, *a, **kw)
            if path.endswith("Harry Potter"):
                raise OSError(60, "Operation timed out")
        with mock.patch("plexfixer.tidy.os.mkdir", side_effect=flaky):
            code, text = self.tidy()
        self.assertEqual(code, 0, text)
        self.assertTrue(self.exists(self.new_folder("Goblet of Fire")))
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_folder_made_and_check_unanswered_is_still_removed_by_undo(self):
        real = os.mkdir
        armed, patcher = self._probe_fails(0)

        def flaky(path, *a, **kw):
            real(path, *a, **kw)
            if path.endswith("Harry Potter"):
                armed["left"] = 1
                raise OSError(60, "Operation timed out")
        with patcher, mock.patch("plexfixer.tidy.os.mkdir", side_effect=flaky):
            self.tidy()
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_folder_removed_but_reply_lost_is_made_again_by_undo(self):
        real = os.rmdir

        def flaky(path):
            real(path)
            raise OSError(60, "Operation timed out")
        with mock.patch("plexfixer.tidy.os.rmdir", side_effect=flaky):
            code, text = self.tidy()
        self.assertFalse(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]"))
        recs = self.journal_lines()
        rmdirs = {r["i"] for r in recs if r.get("type") == "intent" and r["action"] == "rmdir"}
        done = {r["i"] for r in recs if r.get("type") == "done"}
        self.assertTrue(rmdirs and rmdirs <= done)       # the removal is known to have happened
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_undo_list_that_wrongly_says_abandoned_is_still_undone(self):
        self.tidy()
        path = os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL)
        recs = self.journal_lines()
        moves = {r["i"] for r in recs if r.get("type") == "intent"
                 and r["action"] in ("move", "park", "rmdir")}
        with open(path, "w", encoding="utf-8") as fh:
            for r in recs:
                if r.get("type") == "done" and r["i"] in moves:
                    r = {"type": "abandoned", "i": r["i"]}
                fh.write(json.dumps(r) + "\n")
        code, text = self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_no_answer_about_the_new_name_means_no_rename(self):
        real = tidy_mod._probe
        target = os.path.join(*self.new_video("Alien").split("/"))

        def probe(path):
            if path.endswith(target):
                return tidy_mod.UNKNOWN, None
            return real(path)
        with mock.patch.object(tidy_mod, "_probe", side_effect=probe):
            code, text = self.tidy()
        self.assertIn("did not answer", text)
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/"
                                    "Alien.1979.1080p.BluRay.x264-[YTS.MX].mkv"))
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/Subs/English.srt"))

    def test_a_timed_out_check_counts_as_no(self):
        real = os.lstat
        target = os.path.join(*self.new_video("Alien").split("/"))

        def lstat(path, *a, **kw):
            if str(path).endswith(target):
                raise OSError(60, "Operation timed out")
            return real(path, *a, **kw)
        self.assertEqual(tidy_mod._probe(os.path.join(self.tmp, "nope"))[0], tidy_mod.ABSENT)
        with mock.patch("plexfixer.tidy.os.lstat", side_effect=lstat):
            self.assertEqual(tidy_mod._probe(os.path.join(self.lib, target))[0],
                             tidy_mod.UNKNOWN)
            code, text = self.tidy()
        self.assertIn("did not answer", text)
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/"
                                    "Alien.1979.1080p.BluRay.x264-[YTS.MX].mkv"))

    def test_rename_never_replaces_a_file(self):
        a, b = os.path.join(self.tmp, "a.bin"), os.path.join(self.tmp, "b.bin")
        write(a, b"aaa")
        write(b, b"bb")
        for patcher in (mock.patch.object(tidy_mod, "_EXCL", None), NETWORK_RENAME):
            with patcher:
                with self.assertRaises(FileExistsError):
                    tidy_mod._rename(a, b)
            with open(b, "rb") as fh:
                self.assertEqual(fh.read(), b"bb")
            self.assertTrue(os.path.exists(a))

    def test_drive_that_stops_answering_stops_the_run(self):
        def dead(src, dst):
            raise OSError(5, "Input/output error")
        with NETWORK_RENAME, mock.patch.object(tidy_mod, "MAX_FAILS_IN_A_ROW", 2), \
                mock.patch("plexfixer.tidy.os.rename", side_effect=dead):
            code, text = self.tidy()
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertIn("the drive stopped answering", text)
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    # --- the plan and the drive disagree --------------------------------------------

    def test_movie_is_never_moved_into_a_copy_still_waiting_for_holding(self):
        shutil.rmtree(self.lib)
        # The 720p repeat sits in the folder whose name the kept 4K copy will get.
        write(os.path.join(self.lib, "Alien (1979) [4K]", "Alien.1979.720p.mkv"), b"a" * 2000)
        write(os.path.join(self.lib, "Alien (1979) [2160p] [4K]", "Alien.1979.2160p.mkv"),
              b"A" * 5000)
        make_plan(self.lib, self.report, resolutions={"Alien.1979.720p.mkv": (1280, 544)})
        self.assertEqual(self.new_folder("Alien.1979.2160p"), "Alien (1979) [4K]")
        path = os.path.join(self.report, "plan.json")
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
        for g in plan["groups"]:            # as if the clean-up was sure but has not run yet
            g["status"] = "auto"
        for op in plan["operations"]:
            if op["op"] == "to_holding":
                op["status"] = "auto"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        before = snapshot(self.lib)
        code, text = self.tidy()
        self.assertIn("still waiting to go to the holding folder", text)
        self.assertEqual(snapshot(self.lib), before)

    def test_spare_poster_goes_to_holding_once_the_kept_one_is_in_place(self):
        shutil.rmtree(self.lib)
        g = os.path.join(self.lib, "The Good Dinosaur (2015) 1080p")
        write(os.path.join(g, "The Good Dinosaur (2015) 1080p.mp4"), b"v" * 3000)
        write(os.path.join(g, "poster.jpg"), b"s" * 20)
        write(os.path.join(g, "The Good Dinosaur (2015) 1080p-poster.jpg"), b"b" * 80)
        make_plan(self.lib, self.report)
        before = snapshot(self.lib)
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        new = self.new_folder("The Good Dinosaur")
        with open(os.path.join(self.lib, new, "poster.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"b" * 80)
        self.assertFalse(self.exists("The Good Dinosaur (2015) 1080p"))
        self.assertTrue(os.path.isfile(os.path.join(self.run_dir(),
                                                    "The Good Dinosaur (2015) 1080p",
                                                    "poster.jpg")))
        self.undo()
        self.assertEqual(snapshot(self.lib), before)

    def test_new_folder_of_a_movie_that_keeps_its_name_is_not_used(self):
        plan = self.plan()
        sel = tidy_mod.select_steps(plan, tidy_mod.tidy_skips(plan))
        checker = tidy_mod._Checker(self.lib, sel, apply_mod.build_index(plan))
        uid, steps = next((u, s) for u, s in sel.units if u.startswith("Kung"))
        checker.blocked = {tidy_mod._norm(sel.targets[uid])}
        self.assertIn("belongs to a movie that keeps its name", checker.unit_problem(steps))

    def test_accent_spelling_twin_of_a_planned_folder_is_not_used(self):
        plan = self.plan()
        new = self.new_folder("Alien")
        sel = tidy_mod.select_steps(plan, tidy_mod.tidy_skips(plan))
        self.assertIn(tidy_mod._norm(unicodedata.normalize("NFD", new)), sel.plan_mkdirs)
        twin = new.lower()
        os.makedirs(os.path.join(self.lib, twin))              # same name to the server
        code, text = self.tidy()
        if os.path.exists(os.path.join(self.lib, new)) and \
                os.listdir(os.path.join(self.lib, twin)):
            self.fail("files were moved into a folder that was already there")
        self.assertTrue(self.exists("Alien (1979) [1080p] [BluRay] [YTS.MX]/Subs/English.srt"))

    # --- round 2: false stops, retries, sizes, wrong folder, making way ---------------

    def test_one_folder_that_cannot_be_made_does_not_stop_the_run(self):
        real = os.mkdir

        def mkdir(path, *a, **kw):
            if path.endswith("Harry Potter"):
                raise PermissionError(13, "Permission denied")
            return real(path, *a, **kw)
        with mock.patch.object(tidy_mod, "MAX_FAILS_IN_A_ROW", 2), \
                mock.patch.object(tidy_mod, "BATCH", 1), \
                mock.patch("plexfixer.tidy.os.mkdir", side_effect=mkdir):
            code, text = self.tidy()
        self.assertNotIn("stopped answering", text)
        # The second Harry Potter movie is held back with one clear reason.
        self.assertIn("its new folder Harry Potter could not be made", text)
        self.assertTrue(self.exists(self.new_video("Alien")))
        self.assertTrue(self.exists(self.new_video("Kung Fu Panda")))
        self.assertTrue(self.exists("Harry Potter /Harry Potter and the Goblet of Fire (2005) "
                                    "1080p/Harry Potter and the Goblet of Fire (2005) 1080p.mp4"))
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_drive_not_answering_during_the_run_stops_it(self):
        real_pre = tidy_mod.precheck
        lib = self.lib
        patches = []

        def pre(*a, **kw):
            out = real_pre(*a, **kw)
            real = tidy_mod._probe

            def dead(path):
                if path.startswith(lib):
                    return tidy_mod.UNKNOWN, None
                return real(path)
            p = mock.patch.object(tidy_mod, "_probe", side_effect=dead)
            p.start()
            patches.append(p)
            return out
        try:
            with mock.patch.object(tidy_mod, "MAX_FAILS_IN_A_ROW", 2), \
                    mock.patch.object(tidy_mod, "precheck", side_effect=pre):
                code, text = self.tidy()
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertIn("stopped answering", text)
        self.assertEqual(snapshot(self.lib), self.before)

    def test_a_brief_no_answer_is_asked_again(self):
        real = tidy_mod._probe
        once = {"done": False}

        def probe(path):
            if not once["done"] and path.endswith("Kung Fu Panda 3 (2016) 720p.mp4"):
                once["done"] = True
                return tidy_mod.UNKNOWN, None
            return real(path)
        with mock.patch.object(tidy_mod, "_probe", side_effect=probe):
            code, text = self.tidy()
        self.assertEqual(code, 0, text)
        self.assertTrue(once["done"])
        self.assertTrue(self.exists(self.new_video("Kung Fu Panda")))

    def test_hidden_file_parked_before_removing_a_folder_keeps_its_real_size(self):
        self.tidy()
        recs = self.journal_lines()
        ds = [r for r in recs if r.get("type") == "intent" and r["rel"].endswith(".DS_Store")]
        self.assertTrue(ds)
        self.assertTrue(all(r["size"] == 10 for r in ds))
        real = tidy_mod._probe
        calls = {"n": 0}

        def probe(path):
            if path.endswith(".DS_Store"):
                calls["n"] += 1
                if calls["n"] > 1:
                    return tidy_mod.UNKNOWN, None
            return real(path)
        self.undo()
        self.assertEqual(snapshot(self.lib), self.before)

    def test_undo_refuses_a_movie_folder_that_is_not_the_runs(self):
        self.tidy()
        after = snapshot(self.lib)
        with self.assertRaises(apply_mod.ApplyError) as cm:
            tidy_mod.undo_tidy(self.run_dir(), yes=True, library=os.path.dirname(self.lib),
                               out=quiet()[1])
        self.assertIn('movie folder called "Movies"', str(cm.exception))
        other = os.path.join(self.tmp, "elsewhere", "Movies")
        os.makedirs(other)
        with self.assertRaises(apply_mod.ApplyError):
            tidy_mod.undo_tidy(self.run_dir(), yes=True, library=other, out=quiet()[1])
        self.assertEqual(snapshot(self.lib), after)
        self.assertEqual(os.listdir(other), [])
        self.assertEqual(self.undo()[0], 0)        # the right folder still works afterwards
        self.assertEqual(snapshot(self.lib), self.before)

    def test_spare_picture_at_the_new_name_makes_way_in_a_tidy_folder(self):
        shutil.rmtree(self.lib)
        g = os.path.join(self.lib, TIDY_GD)
        write(os.path.join(g, TIDY_GD + ".mp4"), b"v" * 3000)
        write(os.path.join(g, "poster.jpg"), b"s" * 20)
        write(os.path.join(g, TIDY_GD + "-poster.jpg"), b"b" * 80)
        make_plan(self.lib, self.report)
        self.assert_already_tidy("The Good Dinosaur")
        before = snapshot(self.lib)
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        with open(os.path.join(g, "poster.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"b" * 80)
        self.assertFalse(os.path.exists(os.path.join(g, TIDY_GD + "-poster.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(self.run_dir(), TIDY_GD, "poster.jpg")))
        self.undo()
        self.assertEqual(snapshot(self.lib), before)

    def test_a_spare_never_makes_way_for_itself(self):
        from plexfixer.models import Settings
        shutil.rmtree(self.lib)
        # The 4K copy's folder already has the tidy name both copies go to (as Plex versions).
        tidy = "Alien (1979) [4K]"
        write(os.path.join(self.lib, tidy, "Alien (1979) 2160p.mkv"), b"A" * 5000)
        write(os.path.join(self.lib, tidy, "poster.jpg"), b"s" * 20)
        write(os.path.join(self.lib, "Alien (1979) 1080p", "Alien (1979) 1080p.mkv"), b"a" * 3000)
        write(os.path.join(self.lib, "Alien (1979) 1080p", "poster.jpg"), b"b" * 80)
        make_plan(self.lib, self.report,
                  settings=Settings(keep_1080p_with_4k=True, four_k_only=False))
        self.assert_already_tidy("2160p")
        self.assertEqual(self.new_folder("Alien (1979) 1080p"), tidy)
        path = os.path.join(self.report, "plan.json")
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
        for g in plan["groups"]:
            g["status"] = "auto"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        before = snapshot(self.lib)
        self.tidy()
        st = os.stat(os.path.join(self.lib, tidy, "poster.jpg"))
        self.assertIn(st.st_size, (20, 80))         # the folder never loses its only poster
        self.undo()
        self.assertEqual(snapshot(self.lib), before)

    # --- round 3: make-way crash states, name case, one blip at a collection -------------

    def _make_way_library(self, spare_name="poster.jpg"):
        shutil.rmtree(self.lib)
        g = os.path.join(self.lib, TIDY_GD)
        write(os.path.join(g, TIDY_GD + ".mp4"), b"v" * 3000)
        write(os.path.join(g, spare_name), b"s" * 20)
        write(os.path.join(g, TIDY_GD + "-poster.jpg"), b"b" * 80)
        write(os.path.join(self.lib, "Alien (1979) 720p", "Alien (1979) 720p.mkv"), b"a" * 900)
        make_plan(self.lib, self.report)
        self.assert_already_tidy("The Good Dinosaur")
        return g, snapshot(self.lib)

    def _rewrite_journal(self, keep):
        path = os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL)
        recs = self.journal_lines()
        with open(path, "w", encoding="utf-8") as fh:
            for r in recs:
                if keep(r):
                    fh.write(json.dumps(r) + "\n")

    def test_crash_before_a_make_way_park_ran_is_undone_cleanly(self):
        g, before = self._make_way_library()
        self.tidy()
        run = self.run_dir()
        # Put the drive back as if nothing of that movie had run (only intents were written).
        os.rename(os.path.join(g, "poster.jpg"), os.path.join(g, TIDY_GD + "-poster.jpg"))
        os.rename(os.path.join(run, TIDY_GD, "poster.jpg"), os.path.join(g, "poster.jpg"))
        gd = {r["i"] for r in self.journal_lines() if r.get("type") == "intent"
              and r["rel"].startswith("The Good Dinosaur")}
        self._rewrite_journal(lambda r: not (r.get("type") == "done" and r["i"] in gd))
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), before)
        code, text = self.undo()
        self.assertEqual(code, 0, text)

    def test_undo_after_an_undo_that_lost_the_make_way_reply(self):
        g, before = self._make_way_library()
        self.tidy()
        run = self.run_dir()
        # Undo #1 put both pictures back but only noted the spare (the reply for the big one
        # was lost).
        os.rename(os.path.join(g, "poster.jpg"), os.path.join(g, TIDY_GD + "-poster.jpg"))
        os.rename(os.path.join(run, TIDY_GD, "poster.jpg"), os.path.join(g, "poster.jpg"))
        park = next(r["i"] for r in self.journal_lines() if r.get("type") == "intent"
                    and r["action"] == "park" and r["rel"].endswith("poster.jpg"))
        with open(os.path.join(run, tidy_mod.TIDY_JOURNAL), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "undone", "i": park}) + "\n")
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), before)

    def test_spare_whose_name_differs_only_in_case_is_put_back_by_the_first_undo(self):
        g, before = self._make_way_library("Poster.jpg")
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), before)

    def test_one_blip_before_making_a_collection_folder_is_asked_again(self):
        real_batch = tidy_mod._do_batch
        real = tidy_mod._probe
        hp = os.path.join(self.lib, "Harry Potter")
        armed = {"left": 0, "used": 0}

        def blip(path):
            if path == hp and armed["left"]:
                armed["left"] -= 1
                armed["used"] += 1
                return tidy_mod.UNKNOWN, None
            return real(path)

        def batch(journal, entries, *a, **kw):
            if any(e["action"] == "mkdir" and e["rel"] == "Harry Potter" for e in entries):
                armed["left"] = 1          # the check just before os.mkdir gets no answer
            return real_batch(journal, entries, *a, **kw)
        with mock.patch.object(tidy_mod, "_probe", side_effect=blip), \
                mock.patch.object(tidy_mod, "_do_batch", side_effect=batch):
            code, text = self.tidy()
        self.assertEqual(armed["used"], 1)
        self.assertEqual(code, 0, text)
        self.assertTrue(self.exists(self.new_folder("Goblet of Fire")))
        self.assertTrue(self.exists(self.new_folder("Chamber of Secrets")))

    # --- names with accents on a share that only finds the decomposed spelling ---------

    def _nfd_only_share(self):
        """Like the SMB share from a Mac: names are stored decomposed (NFD), a composed
        spelling of an existing name is not found, and new names are stored decomposed."""
        import contextlib
        import unicodedata

        def nfd(p):
            return unicodedata.normalize("NFD", str(p))

        def bad(p):
            return str(p) != nfd(p)
        real = {n: getattr(os, n) for n in ("lstat", "rename", "mkdir", "rmdir", "listdir")}

        def missing(p):
            return FileNotFoundError(2, "No such file or directory", str(p))

        def lstat(p, *a, **kw):
            if bad(p):
                raise missing(p)
            return real["lstat"](p, *a, **kw)

        def rename(src, dst):
            if bad(src) or bad(os.path.dirname(dst)):
                raise missing(src)
            return real["rename"](src, nfd(dst))

        def mkdir(p, *a, **kw):
            if bad(os.path.dirname(p)):
                raise missing(p)
            return real["mkdir"](nfd(p), *a, **kw)

        def rmdir(p):
            if bad(p):
                raise missing(p)
            return real["rmdir"](p)

        def listdir(p="."):
            if bad(p):
                raise missing(p)
            return real["listdir"](p)
        stack = contextlib.ExitStack()
        stack.enter_context(NETWORK_RENAME)
        for name, fn in (("lstat", lstat), ("rename", rename), ("mkdir", mkdir),
                         ("rmdir", rmdir), ("listdir", listdir)):
            stack.enter_context(mock.patch("plexfixer.tidy.os." + name, side_effect=fn))
        return stack

    def test_accented_names_on_a_share_that_lists_them_decomposed(self):
        import unicodedata
        shutil.rmtree(self.lib)
        nfd = lambda t: unicodedata.normalize("NFD", t)
        box = os.path.join(self.lib, nfd("Pokémon Movies "))
        for title, size in (("Pokémon Black (2011) 720p", 3000), ("Pokémon White (2011) 720p", 3100),
                            ("Pokémon Genesect (2013) 720p", 3200)):
            folder = os.path.join(box, nfd(title))
            write(os.path.join(folder, nfd(title) + ".mkv"), b"p" * size)
            write(os.path.join(folder, nfd(title) + "-poster.jpg"), b"q" * 50)
            write(os.path.join(folder, "Subs", "English.srt"), b"s" * 40)
        amelie = os.path.join(self.lib, nfd("Amélie (2001) 1080p"))
        write(os.path.join(amelie, nfd("Amélie (2001) 1080p.mp4")), b"a" * 2900)
        write(os.path.join(amelie, ".DS_Store"), b"d" * 10)
        make_plan(self.lib, self.report)
        before = snapshot(self.lib)
        with self._nfd_only_share():
            code, text = self.tidy(yes=False)
            self.assertNotIn("keep their names because something", text)
            code, text = self.tidy()
        self.assertEqual(code, 0, text)
        self.assertNotIn("could not be done", text)
        after = snapshot(self.lib)
        self.assertIn(nfd(self.new_video("Amélie")), after)      # stored decomposed by the share
        genesect = self.new_video("Genesect")
        self.assertTrue(genesect.startswith("Pokémon Movies/Pokémon Genesect (2013)"), genesect)
        self.assertIn(nfd(genesect), after)
        self.assertNotIn(nfd("Pokémon Movies /"), after)
        with self._nfd_only_share():
            code, text = self.undo(yes=False)
            self.assertNotIn("left as they are", text)
            code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(snapshot(self.lib), before)

    def test_plan_sees_decomposed_names_as_the_same_names(self):
        import unicodedata
        shutil.rmtree(self.lib)
        nfd = lambda t: unicodedata.normalize("NFD", t)
        tidy_one = os.path.join(self.lib, nfd("Amélie (2001) [1080p]"))     # its tidy name
        write(os.path.join(tidy_one, nfd("Amélie (2001) [1080p].mp4")), b"a" * 2900)
        write(os.path.join(tidy_one, "poster.jpg"), b"p" * 30)
        box = os.path.join(self.lib, nfd("Pokémon Movies"))
        write(os.path.join(box, nfd("Pokémon Black (2011)"), nfd("Pokémon Black (2011).mkv")),
              b"b" * 3000)
        write(os.path.join(self.lib, nfd("Pokémon White (2011) 720p"),
                           nfd("Pokémon White (2011) 720p.mkv")), b"w" * 3100)
        make_plan(self.lib, self.report)
        with open(os.path.join(self.report, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        moves = [o for o in plan["operations"] if o["op"] == "move"]
        mkdirs = [o["dst"] for o in plan["operations"] if o["op"] == "mkdir"]
        self.assertFalse([o for o in moves if "Am" in o["src"]], moves)     # already tidy
        self.assertNotIn("Pokémon Movies", [unicodedata.normalize("NFC", d) for d in mkdirs])
        self.assertTrue([o for o in moves if "White" in o["src"]])

    def test_year_check(self):
        plan = {"identities": {"A (2010) 720p/A (2010) 720p.mp4": {"year": 2006},
                               "B (2001) 720p/B.2001.mkv": {"year": 2001},
                               "Blade Runner 2049 (2017)/x.mkv": {"year": 2017},
                               "Pixels 1080p/Pixels 1080p.mp4": {"year": 2015}},
                "groups": [], "operations": [], "needs_lookup": []}
        skips = tidy_mod.tidy_skips(plan)
        self.assertEqual(list(skips), ["A (2010) 720p/A (2010) 720p.mp4"])

    def test_year_check_trusts_a_name_fixed_by_hand(self):
        # Same year mismatch twice; only the one fixed in fixes.json gets its new name.
        plan = {"identities": {"A (2010) 720p/A (2010) 720p.mp4": {"year": 2006, "source": "fix"},
                               "B (2010) 720p/B (2010) 720p.mp4": {"year": 2006, "source": "nfo"}},
                "groups": [], "operations": [], "needs_lookup": []}
        skips = tidy_mod.tidy_skips(plan)
        self.assertEqual(list(skips), ["B (2010) 720p/B (2010) 720p.mp4"])

    def test_fixes_leave_alone_keeps_the_names(self):
        uid = "C (2001)/C (2001).mkv"
        plan = {"identities": {uid: {"year": 2001}}, "groups": [], "operations": [],
                "needs_lookup": []}
        self.assertEqual(tidy_mod.tidy_skips(plan), {})
        plan["summary"] = {"fixes": {"leave_alone": {uid: "a TV episode, not a movie"}}}
        self.assertEqual(tidy_mod.tidy_skips(plan), {uid: "a TV episode, not a movie"})


if __name__ == "__main__":
    unittest.main()
