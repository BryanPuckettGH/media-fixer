"""Tests for plexfixer.apply: stage 1 moves to the holding folder, and undo.

Every test builds a small throw-away library in a temp folder, makes a real plan
for it with the normal pipeline (fake ffprobe results), and checks the drive
before and after.
"""
from __future__ import annotations

import datetime
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from plexfixer import apply as apply_mod
from plexfixer import cli
from plexfixer import probe as probe_mod
from plexfixer.fsview import RealFS
from plexfixer.models import ProbeInfo, Settings, to_jsonable
from plexfixer.scan import scan_library

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
KFP3_NFO = os.path.join(HERE, "fixtures", "nfo", "Kung_Fu_Panda_3_(2016)_720p.nfo")
NOW = datetime.datetime(2026, 11, 7, 21, 0, 0)

RES = {"2160p": (3840, 1600), "1080p": (1920, 816), "720p": (1280, 544)}


def write(path, data=b"x" * 100):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def snapshot(root):
    """Every file and folder under root with size and mtime (ns)."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for d in dirnames:
            out[os.path.relpath(os.path.join(dirpath, d), root) + "/"] = None
        for f in filenames:
            full = os.path.join(dirpath, f)
            st = os.stat(full)
            out[os.path.relpath(full, root)] = (st.st_size, st.st_mtime_ns)
    return out


def build_library(base):
    """A small library: a clear-cut duplicate, a sample, junk and a .DS_Store."""
    lib = os.path.join(base, "share", "Movies")
    with open(KFP3_NFO, "rb") as fh:
        nfo = fh.read()
    for q, size in (("1080p", 3000), ("720p", 2000)):
        folder = os.path.join(lib, "Kung Fu Panda 3 (2016) {}".format(q))
        write(os.path.join(folder, "Kung Fu Panda 3 (2016) {}.mp4".format(q)), b"v" * size)
        write(os.path.join(folder, "Kung Fu Panda 3 (2016) {}.nfo".format(q)), nfo)
        write(os.path.join(folder, "Kung Fu Panda 3 (2016) {}-poster.jpg".format(q)), b"p" * 50)
    alien = os.path.join(lib, "Alien (1979) 1080p")
    write(os.path.join(alien, "Alien (1979) 1080p.mkv"), b"a" * 4000)
    write(os.path.join(alien, "Alien (1979) 1080p-sample.mkv"), b"s" * 300)
    write(os.path.join(alien, "www.YTS.MX.jpg"), b"j" * 70)
    write(os.path.join(alien, "YTSProxies.com.txt"), b"t" * 30)
    write(os.path.join(alien, ".DS_Store"), b"d" * 10)
    write(os.path.join(lib, ".DS_Store"), b"d" * 12)
    return lib


def make_plan(lib, report_dir, settings=None, resolutions=None, minutes=None):
    """Scan lib, give every movie a fake ffprobe result, plan, write plan.json.

    resolutions / minutes: {file name ending: value} overrides for particular videos.
    """
    settings = settings or Settings()
    scan = scan_library(RealFS(lib), settings)
    for unit in scan.units:
        override = next((v for k, v in (resolutions or {}).items() if unit.id.endswith(k)), None)
        length = next((v for k, v in (minutes or {}).items() if unit.id.endswith(k)), 95)
        quality = None
        for parsed in (unit.parsed_folder, unit.parsed_file):
            if parsed is not None and parsed.quality:
                quality = parsed.quality
                break
        width, height = override or RES.get(quality or "1080p", (1920, 816))
        tier, label = probe_mod.compute_tier(width, height)
        unit.probe = ProbeInfo(ok=True, width=width, height=height, duration_s=length * 60.0,
                               video_codec="h264", bit_rate=width * 2000, tier=tier,
                               tier_label=label)
    holding = os.path.join(os.path.dirname(lib), settings.holding_dirname)
    plan = cli.build_plan(scan, settings, holding, "2026-11-07T20:00:00")
    os.makedirs(report_dir, exist_ok=True)
    with open(os.path.join(report_dir, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(to_jsonable(plan), fh)
    return holding


def quiet():
    lines = []
    return lines, lines.append


class ApplyTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-apply-")
        self.lib = build_library(self.tmp)
        self.report = os.path.join(self.tmp, "report")
        self.holding = make_plan(self.lib, self.report)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def apply(self, yes=True, **kw):
        lines, out = quiet()
        code = apply_mod.apply_plan(self.report, yes=yes, now=NOW, out=out, **kw)
        return code, "\n".join(lines)

    def run_dirs(self):
        if not os.path.isdir(self.holding):
            return []
        return sorted(os.path.join(self.holding, d) for d in os.listdir(self.holding)
                      if os.path.isdir(os.path.join(self.holding, d)))


class PlanShapeTests(ApplyTestBase):
    def test_plan_has_the_expected_auto_moves(self):
        _path, plan = apply_mod.load_plan(self.report)
        ops = apply_mod.select_ops(plan)
        cats = sorted((op["category"], op["src"]) for op in ops)
        self.assertIn(("duplicate", "Kung Fu Panda 3 (2016) 720p"), cats)
        self.assertIn(("sample", "Alien (1979) 1080p/Alien (1979) 1080p-sample.mkv"), cats)
        self.assertIn(("junk", "Alien (1979) 1080p/www.YTS.MX.jpg"), cats)


class DryRunTests(ApplyTestBase):
    def test_dry_run_changes_nothing(self):
        before = snapshot(os.path.dirname(self.lib))
        code, text = self.apply(yes=False)
        self.assertEqual(code, 0)
        self.assertEqual(snapshot(os.path.dirname(self.lib)), before)
        self.assertFalse(os.path.exists(self.holding))
        self.assertIn("dry run", text)
        self.assertIn("duplicate copies", text)


class ApplyAndUndoTests(ApplyTestBase):
    def test_apply_moves_only_the_planned_items_and_undo_restores(self):
        before = snapshot(self.lib)
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        # the duplicate folder, the sample and the two junk files are gone from the library
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Kung Fu Panda 3 (2016) 720p")))
        alien = os.path.join(self.lib, "Alien (1979) 1080p")
        self.assertEqual(sorted(os.listdir(alien)), [".DS_Store", "Alien (1979) 1080p.mkv"])
        # the kept copy and the system files are untouched
        keeper = os.path.join(self.lib, "Kung Fu Panda 3 (2016) 1080p")
        self.assertEqual(len(os.listdir(keeper)), 3)
        self.assertTrue(os.path.exists(os.path.join(self.lib, ".DS_Store")))
        # everything is in one dated run folder, with the same relative paths
        runs = self.run_dirs()
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertTrue(os.path.isfile(os.path.join(run, "Kung Fu Panda 3 (2016) 720p",
                                                    "Kung Fu Panda 3 (2016) 720p.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(run, "Alien (1979) 1080p", "www.YTS.MX.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(self.holding, apply_mod.README_NAME)))
        j = apply_mod.read_journal(run)
        header, moves = j.header, j.moves
        self.assertEqual(header["library"], os.path.abspath(self.lib))
        self.assertEqual(len(moves), 4)
        self.assertTrue(os.path.isfile(os.path.join(self.report, apply_mod.RESULT_NAME)))
        # undo: dry run first, then for real
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=False, out=out), 0)
        self.assertNotEqual(snapshot(self.lib), before)
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0)
        self.assertEqual(snapshot(self.lib), before)

    def test_limit_moves_only_n(self):
        code, _ = self.apply(limit=1)
        self.assertEqual(code, 0)
        moves = apply_mod.read_journal(self.run_dirs()[0]).moves
        self.assertEqual(len(moves), 1)

    def test_only_one_category(self):
        code, _ = self.apply(categories=("junk",))
        self.assertEqual(code, 0)
        moves = apply_mod.read_journal(self.run_dirs()[0]).moves
        self.assertEqual({m["category"] for m in moves}, {"junk"})
        self.assertTrue(os.path.exists(os.path.join(self.lib, "Kung Fu Panda 3 (2016) 720p")))

    def test_second_run_finds_nothing_left_and_gets_its_own_folder(self):
        self.apply()
        code, text = self.apply()
        self.assertEqual(code, 0)
        self.assertIn("Nothing to move", text)

    def test_ctrl_c_midway_keeps_an_accurate_undo_list(self):
        before = snapshot(self.lib)
        real_rename = os.rename
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                os.kill(os.getpid(), signal.SIGINT)     # Ctrl-C arrives during this move
            return real_rename(src, dst)

        with mock.patch("plexfixer.tidy._EXCL", False), mock.patch("plexfixer.apply.os.rename", side_effect=flaky):
            code, _ = self.apply()
        self.assertEqual(code, apply_mod.EXIT_INTERRUPTED)
        run = self.run_dirs()[0]
        moves = apply_mod.read_journal(run).moves
        self.assertEqual(len(moves), 2)              # the move in progress finished and is listed
        self.assertEqual(calls["n"], 2)              # and nothing after it was started
        lines, out = quiet()
        apply_mod.undo_run(run, yes=True, out=out)
        self.assertEqual(snapshot(self.lib), before)

    def test_undo_leaves_things_alone_when_the_name_is_taken_again(self):
        self.apply()
        run = self.run_dirs()[0]
        write(os.path.join(self.lib, "Alien (1979) 1080p", "www.YTS.MX.jpg"), b"new")
        lines, out = quiet()
        code = apply_mod.undo_run(run, yes=True, out=out)
        self.assertEqual(code, apply_mod.EXIT_ERROR)    # honest: one item could not go back
        with open(os.path.join(self.lib, "Alien (1979) 1080p", "www.YTS.MX.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"new")
        self.assertIn("something with that name is back", "\n".join(lines))


class SafetySkipTests(ApplyTestBase):
    def skipped(self):
        _p, plan = apply_mod.load_plan(self.report)
        run = apply_mod.make_run_dir(self.holding, NOW)
        pre = apply_mod.preflight(plan, os.path.abspath(self.lib), run, apply_mod.select_ops(plan))
        return {s.relpath: s.reason for s in pre.skipped}, pre

    def test_changed_file_is_skipped(self):
        write(os.path.join(self.lib, "Alien (1979) 1080p", "www.YTS.MX.jpg"), b"j" * 71)
        skipped, _ = self.skipped()
        self.assertIn("changed since the scan", skipped["Alien (1979) 1080p/www.YTS.MX.jpg"])

    def test_missing_keeper_blocks_the_duplicate(self):
        os.remove(os.path.join(self.lib, "Kung Fu Panda 3 (2016) 1080p",
                               "Kung Fu Panda 3 (2016) 1080p.mp4"))
        skipped, pre = self.skipped()
        self.assertIn("kept is missing", skipped["Kung Fu Panda 3 (2016) 720p"])
        self.assertNotIn("Kung Fu Panda 3 (2016) 720p", [m.relpath for m in pre.ready])

    def test_changed_keeper_blocks_the_duplicate(self):
        write(os.path.join(self.lib, "Kung Fu Panda 3 (2016) 1080p",
                           "Kung Fu Panda 3 (2016) 1080p.mp4"), b"v" * 10)
        skipped, _ = self.skipped()
        self.assertIn("kept is missing or changed", skipped["Kung Fu Panda 3 (2016) 720p"])

    def test_new_file_in_duplicate_folder_blocks_it(self):
        write(os.path.join(self.lib, "Kung Fu Panda 3 (2016) 720p", "NEW 4K copy.mkv"), b"n")
        skipped, _ = self.skipped()
        self.assertIn("did not check", skipped["Kung Fu Panda 3 (2016) 720p"])

    def test_ds_store_appearing_in_duplicate_folder_is_fine(self):
        write(os.path.join(self.lib, "Kung Fu Panda 3 (2016) 720p", ".DS_Store"), b"d")
        skipped, pre = self.skipped()
        self.assertNotIn("Kung Fu Panda 3 (2016) 720p", skipped)
        self.assertIn("Kung Fu Panda 3 (2016) 720p", [m.relpath for m in pre.ready])

    def test_missing_item_is_skipped(self):
        os.remove(os.path.join(self.lib, "Alien (1979) 1080p", "YTSProxies.com.txt"))
        skipped, _ = self.skipped()
        self.assertIn("no longer there", skipped["Alien (1979) 1080p/YTSProxies.com.txt"])

    @unittest.skipIf(sys.platform == "win32", "symlinks need extra rights on Windows")
    def test_symlink_is_skipped(self):
        target = os.path.join(self.tmp, "elsewhere.jpg")
        write(target, b"j" * 70)
        link = os.path.join(self.lib, "Alien (1979) 1080p", "www.YTS.MX.jpg")
        os.remove(link)
        os.symlink(target, link)
        skipped, _ = self.skipped()
        self.assertIn("shortcut", skipped["Alien (1979) 1080p/www.YTS.MX.jpg"])

    def test_unsafe_paths_in_a_tampered_plan_are_skipped(self):
        path = os.path.join(self.report, "plan.json")
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
        plan["operations"].append({"op": "to_holding", "src": "../outside.txt", "dst": "x",
                                   "category": "junk", "status": "auto", "reason": "test"})
        plan["operations"].append({"op": "to_holding", "src": "/etc/hosts", "dst": "y",
                                   "category": "junk", "status": "auto", "reason": "test"})
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        skipped, _ = self.skipped()
        self.assertIn("unsafe path", skipped["../outside.txt"])
        self.assertIn("unsafe path", skipped["/etc/hosts"])

    def test_review_items_are_not_selected(self):
        _p, plan = apply_mod.load_plan(self.report)
        for op in plan["operations"]:
            op["status"] = "review"
        self.assertEqual(apply_mod.select_ops(plan), [])

    def test_existing_name_in_holding_is_skipped_at_move_time(self):
        _p, plan = apply_mod.load_plan(self.report)
        run = apply_mod.make_run_dir(self.holding, NOW)
        pre = apply_mod.preflight(plan, os.path.abspath(self.lib), run, apply_mod.select_ops(plan))
        first = pre.ready[0]
        write(first.dst, b"already here")          # appears after the checks, before the move
        result = apply_mod.run_moves(pre.ready, run, {"library": self.lib})
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("already", result["failed"][0]["reason"])
        self.assertEqual(len(result["moved"]), len(pre.ready) - 1)
        self.assertTrue(os.path.lexists(first.src))  # left where it was
        with open(first.dst, "rb") as fh:
            self.assertEqual(fh.read(), b"already here")


class ReviewFixTests(unittest.TestCase):
    """Cases found by the safety review."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-apply-")
        self.report = os.path.join(self.tmp, "report")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan_and_preflight(self, lib, copy_subs=True, **kw):
        holding = make_plan(lib, self.report, **kw)
        _p, plan = apply_mod.load_plan(self.report)
        run = apply_mod.make_run_dir(holding, NOW)
        pre = apply_mod.preflight(plan, os.path.abspath(lib), run, apply_mod.select_ops(plan),
                                  copy_subs=copy_subs)
        return plan, pre

    def test_shared_folder_keeps_the_kept_copys_nfo_and_art(self):
        lib = os.path.join(self.tmp, "share", "Movies")
        with open(KFP3_NFO, "rb") as fh:
            nfo = fh.read()
        folder = os.path.join(lib, "Kung Fu Panda 3 (2016) 720p")
        write(os.path.join(folder, "Kung Fu Panda 3 (2016) 720p.mp4"), b"v" * 3000)
        write(os.path.join(folder, "Kung Fu Panda 3 (2016) 720p.m4v"), b"m" * 1000)
        write(os.path.join(folder, "Kung Fu Panda 3 (2016) 720p.nfo"), nfo)
        write(os.path.join(folder, "Kung Fu Panda 3 (2016) 720p-poster.jpg"), b"p" * 50)
        write(os.path.join(folder, "movieset-poster.jpg"), b"s" * 40)
        _plan, pre = self.plan_and_preflight(
            lib, resolutions={".mp4": (1280, 544), ".m4v": (464, 336)})
        ready = [m.relpath for m in pre.ready if m.category == "duplicate"]
        self.assertEqual(ready, ["Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p.m4v"])
        skipped = {s.relpath: s.reason for s in pre.skipped}
        for name in ("Kung Fu Panda 3 (2016) 720p.nfo", "Kung Fu Panda 3 (2016) 720p-poster.jpg",
                     "movieset-poster.jpg"):
            rel = "Kung Fu Panda 3 (2016) 720p/" + name
            if rel in skipped:
                self.assertIn("belong to the copy that is kept", skipped[rel])
            self.assertNotIn(rel, [m.relpath for m in pre.ready])

    def test_keepers_own_junk_does_not_block_the_duplicate(self):
        lib = build_library(self.tmp)
        write(os.path.join(lib, "Kung Fu Panda 3 (2016) 1080p", "www.YTS.MX.jpg"), b"j" * 70)
        _plan, pre = self.plan_and_preflight(lib)
        ready = [m.relpath for m in pre.ready]
        self.assertIn("Kung Fu Panda 3 (2016) 720p", ready)
        self.assertIn("Kung Fu Panda 3 (2016) 1080p/www.YTS.MX.jpg", ready)

    def test_without_subtitle_copying_the_copy_with_extra_subtitles_stays(self):
        lib = build_library(self.tmp)
        sub = os.path.join(lib, "Kung Fu Panda 3 (2016) 720p", "Kung Fu Panda 3 (2016) 720p.en.srt")
        write(sub, b"1\n00:00:01,000 --> 00:00:02,000\nHi\n")
        _plan, pre = self.plan_and_preflight(lib, copy_subs=False)
        skipped = {s.relpath: s.reason for s in pre.skipped}
        self.assertIn("subtitle", skipped["Kung Fu Panda 3 (2016) 720p"])

    def test_same_language_subtitles_on_the_kept_copy_are_fine(self):
        lib = build_library(self.tmp)
        for q in ("720p", "1080p"):
            write(os.path.join(lib, "Kung Fu Panda 3 (2016) " + q,
                               "Kung Fu Panda 3 (2016) {}.en.srt".format(q)), b"1\n")
        _plan, pre = self.plan_and_preflight(lib)
        self.assertIn("Kung Fu Panda 3 (2016) 720p", [m.relpath for m in pre.ready])

    def test_a_few_minutes_longer_copy_is_not_removed_automatically(self):
        lib = build_library(self.tmp)
        plan, pre = self.plan_and_preflight(
            lib, minutes={"1080p.mp4": 95, "720p.mp4": 97})
        group = next(g for g in plan["groups"] if "Kung Fu Panda 3" in g["title"])
        self.assertEqual(group["status"], "review")
        self.assertIn("duration_differs", group["flags"])
        self.assertNotIn("Kung Fu Panda 3 (2016) 720p", [m.relpath for m in pre.ready])


class UndoRobustnessTests(ApplyTestBase):
    def test_undo_after_the_run_folder_was_renamed(self):
        before = snapshot(self.lib)
        self.apply()
        run = self.run_dirs()[0]
        renamed = run + " (moved)"
        os.rename(run, renamed)
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(renamed, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_undo_with_a_new_library_path(self):
        self.apply()
        run = self.run_dirs()[0]
        new_lib = self.lib + " renamed"
        os.rename(self.lib, new_lib)
        lines, out = quiet()
        with self.assertRaises(apply_mod.ApplyError):
            apply_mod.undo_run(run, yes=True, out=out)
        self.assertEqual(apply_mod.undo_run(run, yes=True, library=new_lib, out=out), 0)
        self.assertTrue(os.path.isdir(os.path.join(new_lib, "Kung Fu Panda 3 (2016) 720p")))

    def test_undo_reports_items_missing_from_holding(self):
        self.apply()
        run = self.run_dirs()[0]
        os.remove(os.path.join(run, "Alien (1979) 1080p", "www.YTS.MX.jpg"))
        lines, out = quiet()
        code = apply_mod.undo_run(run, yes=True, out=out)
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertIn("no longer in the holding folder", "\n".join(lines))

    def test_second_undo_is_fine(self):
        self.apply()
        run = self.run_dirs()[0]
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0)
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0)
        self.assertIn("already back", "\n".join(lines))

    def test_pending_intent_is_put_back(self):
        """A crash between the move and its 'move' record: the intent alone is enough."""
        before = snapshot(self.lib)
        self.apply(limit=1)
        run = self.run_dirs()[0]
        path = os.path.join(run, apply_mod.JOURNAL_NAME)
        with open(path, encoding="utf-8") as fh:
            lines = [l for l in fh.read().splitlines() if '"type": "move"' not in l]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        j = apply_mod.read_journal(run)
        self.assertTrue(j.moves and j.moves[0].get("pending"))
        out_lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0)
        self.assertEqual(snapshot(self.lib), before)

    def test_damaged_line_makes_undo_report_a_problem(self):
        self.apply()
        run = self.run_dirs()[0]
        with open(os.path.join(run, apply_mod.JOURNAL_NAME), "a", encoding="utf-8") as fh:
            fh.write("{this is not json\n")
        lines, out = quiet()
        code = apply_mod.undo_run(run, yes=True, out=out)
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertIn("could not be read", "\n".join(lines))

    def test_undo_does_not_rebuild_a_missing_folder(self):
        self.apply(categories=("junk",))
        run = self.run_dirs()[0]
        shutil.rmtree(os.path.join(self.lib, "Alien (1979) 1080p"))
        lines, out = quiet()
        code = apply_mod.undo_run(run, yes=True, out=out)
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Alien (1979) 1080p")))
        self.assertIn("folder is no longer in the movie folder", "\n".join(lines))


class SafeJoinTests(unittest.TestCase):
    def test_rejects_escapes(self):
        for bad in ("", "/etc/hosts", "\\server\\x", "../x", "a/../../x", "a//b", "a/./b",
                    "a\\..\\..\\x", "C:/x", "a/b:c"):
            with self.assertRaises(ValueError, msg=bad):
                apply_mod.safe_join("/lib", bad)

    def test_accepts_normal_names(self):
        self.assertEqual(apply_mod.safe_join("/lib", "A (2000)/a.mkv"),
                         os.path.join("/lib", "A (2000)", "a.mkv"))


class LocationTests(ApplyTestBase):
    def test_holding_inside_library_is_refused(self):
        lines, out = quiet()
        with self.assertRaises(apply_mod.ApplyError):
            apply_mod.apply_plan(self.report, yes=True, holding=os.path.join(self.lib, "hold"),
                                 out=out)

    def test_wrong_library_is_refused(self):
        other = os.path.join(self.tmp, "Other")
        os.makedirs(other)
        lines, out = quiet()
        with self.assertRaises(apply_mod.ApplyError):
            apply_mod.apply_plan(self.report, yes=True, library=other, out=out)

    def test_missing_library_is_refused(self):
        shutil.rmtree(self.lib)
        lines, out = quiet()
        with self.assertRaises(apply_mod.ApplyError):
            apply_mod.apply_plan(self.report, yes=True, out=out)

    def test_different_drive_is_refused(self):
        real_stat = os.stat

        class FakeStat:
            def __init__(self, st, dev):
                self._st, self.st_dev = st, dev

            def __getattr__(self, name):
                return getattr(self._st, name)

        def fake_stat(path, *a, **kw):
            st = real_stat(path, *a, **kw)
            dev = 999 if os.path.abspath(path) == os.path.abspath(self.lib) else st.st_dev
            return FakeStat(st, dev)

        _p, plan = apply_mod.load_plan(self.report)
        with mock.patch("plexfixer.apply.os.stat", side_effect=fake_stat):
            with self.assertRaises(apply_mod.ApplyError) as ctx:
                apply_mod.check_locations(plan, os.path.abspath(self.lib), self.holding)
        self.assertIn("different drive", str(ctx.exception))

    def test_not_a_plan_is_refused(self):
        bad = os.path.join(self.tmp, "bad")
        os.makedirs(bad)
        with open(os.path.join(bad, "plan.json"), "w") as fh:
            fh.write("{}")
        with self.assertRaises(apply_mod.ApplyError):
            apply_mod.load_plan(bad)


SRT = b"1\n00:00:01,000 --> 00:00:02,000\nHello\n"
K720 = "Kung Fu Panda 3 (2016) 720p"
K1080 = "Kung Fu Panda 3 (2016) 1080p"


class SubtitleCopyTests(unittest.TestCase):
    """A removed copy's extra subtitles go next to the kept copy first."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-subs-")
        self.report = os.path.join(self.tmp, "report")
        self.lib = build_library(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan(self, **kw):
        self.holding = make_plan(self.lib, self.report, **kw)

    def apply(self, yes=True, **kw):
        lines, out = quiet()
        code = apply_mod.apply_plan(self.report, yes=yes, now=NOW, out=out, **kw)
        return code, "\n".join(lines)

    def run_dir(self):
        return sorted(os.path.join(self.holding, d) for d in os.listdir(self.holding)
                      if os.path.isdir(os.path.join(self.holding, d)))[-1]

    def keeper(self, *names):
        return os.path.join(self.lib, K1080, *names)

    def test_extra_subtitle_is_copied_then_the_copy_moves_and_undo_restores(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        self.assertIn("Copied 1 subtitle", text)
        with open(self.keeper(K1080 + ".en.srt"), "rb") as fh:
            self.assertEqual(fh.read(), SRT)
        self.assertFalse(os.path.exists(os.path.join(self.lib, K720)))
        run = self.run_dir()
        self.assertTrue(os.path.isfile(os.path.join(run, K720, K720 + ".en.srt")))
        j = apply_mod.read_journal(run)
        copies = [m for m in j.moves if m.get("action") == "copy"]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0]["lib_dst"], K1080 + "/" + K1080 + ".en.srt")
        # the copy comes before the move of the copy it belongs to
        self.assertLess(copies[0]["i"], next(m["i"] for m in j.moves if m["rel"] == K720))
        self.assertEqual(j.header["subtitle_copies"], 1)
        # no temporary files are left anywhere
        self.assertFalse([p for p in snapshot(self.lib) if apply_mod.PARTIAL_SUFFIX in p])
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=False, out=out), 0)
        self.assertIn("1 subtitle files that were copied", "\n".join(lines))
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)
        # the copied file was not deleted, only taken back out into the run folder
        self.assertTrue(os.path.isfile(os.path.join(run, apply_mod.UNDONE_DIR, K1080,
                                                    K1080 + ".en.srt")))
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0)

    def test_dry_run_lists_the_copies_and_changes_nothing(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(os.path.dirname(self.lib))
        code, text = self.apply(yes=False)
        self.assertEqual(code, 0)
        self.assertEqual(snapshot(os.path.dirname(self.lib)), before)
        self.assertIn("subtitle files are first copied", text)
        self.assertIn(K1080 + "/" + K1080 + ".en.srt", text)

    def test_subtitles_in_a_subs_folder_get_a_language_name(self):
        write(os.path.join(self.lib, K720, "Subs", "English.srt"), SRT)
        write(os.path.join(self.lib, K720, "Subs", "Spanish.srt"), SRT + b"es")
        self.plan()
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".en.srt")))
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".es.srt")))

    def test_only_missing_languages_are_copied(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        write(os.path.join(self.lib, K720, K720 + ".fr.srt"), SRT + b"fr")
        write(self.keeper(K1080 + ".en.srt"), b"the kept copy's own")
        self.plan()
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        with open(self.keeper(K1080 + ".en.srt"), "rb") as fh:
            self.assertEqual(fh.read(), b"the kept copy's own")
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".fr.srt")))

    def test_a_name_that_appeared_after_the_scan_is_never_overwritten(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        write(self.keeper(K1080 + ".en.srt"), b"made after the scan")
        code, text = self.apply()
        with open(self.keeper(K1080 + ".en.srt"), "rb") as fh:
            self.assertEqual(fh.read(), b"made after the scan")
        if code == 0:       # it may use another free name...
            self.assertFalse(os.path.exists(os.path.join(self.lib, K720)))
        else:               # ...or leave the copy alone; never overwrite
            self.assertTrue(os.path.exists(os.path.join(self.lib, K720)))

    def test_different_length_copy_keeps_its_subtitles_and_stays(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        settings = Settings()
        settings.auto_duration_gap_s = 300.0
        self.plan(settings=settings, minutes={"1080p.mp4": 95, "720p.mp4": 97})
        code, text = self.apply()
        self.assertTrue(os.path.exists(os.path.join(self.lib, K720)))
        self.assertFalse(os.path.exists(self.keeper(K1080 + ".en.srt")))
        self.assertIn("might not fit", text)

    def test_failed_copy_leaves_the_removed_copy_in_place(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()

        def broken(src, dst, **kw):
            with open(dst, "wb") as fh:
                fh.write(b"half")
            raise OSError(28, "No space left on device")
        with mock.patch.object(apply_mod.shutil, "copyfile", side_effect=broken):
            code, text = self.apply()
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertTrue(os.path.exists(os.path.join(self.lib, K720, K720 + ".en.srt")))
        self.assertFalse(os.path.exists(self.keeper(K1080 + ".en.srt")))
        self.assertFalse([p for p in snapshot(self.lib) if apply_mod.PARTIAL_SUFFIX in p])
        self.assertIn("subtitles could not be copied", text)
        # the half-written file was parked in the run folder, not left in the movie folder
        run = self.run_dir()
        parked = [p for p in snapshot(run) if apply_mod.PARTIAL_SUFFIX in p]
        self.assertEqual(len(parked), 1)

    def test_two_removed_copies_with_the_same_language_copy_once(self):
        with open(KFP3_NFO, "rb") as fh:
            nfo = fh.read()
        other = "Kung Fu Panda 3 (2016) [720p] [YTS.MX]"
        write(os.path.join(self.lib, other, "Kung.Fu.Panda.3.2016.720p.mp4"), b"w" * 1900)
        write(os.path.join(self.lib, other, "Kung.Fu.Panda.3.2016.720p.nfo"), nfo)
        write(os.path.join(self.lib, other, "Kung.Fu.Panda.3.2016.720p.en.srt"), SRT + b"b")
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        subs = [n for n in os.listdir(self.keeper()) if n.endswith(".srt")]
        self.assertEqual(subs, [K1080 + ".en.srt"])
        self.assertFalse(os.path.exists(os.path.join(self.lib, K720)))
        self.assertFalse(os.path.exists(os.path.join(self.lib, other)))

    def test_pending_copy_is_taken_back_out_by_undo(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply()
        run = self.run_dir()
        path = os.path.join(run, apply_mod.JOURNAL_NAME)
        with open(path, encoding="utf-8") as fh:
            lines = [l for l in fh.read().splitlines()
                     if not ('"type": "move"' in l and '"action": "copy"' in l)]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    # -- undo, run again, then undo the OLD run by mistake ------------------------

    def redo_after_undo(self, strip_notes=False, drop_taken_out=False):
        """Run, undo, then run the same plan again. Returns (old run, new run, before)."""
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply()
        old = self.run_dir()
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(old, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)
        if strip_notes:          # an undo list from before undo wrote its notes
            path = os.path.join(old, apply_mod.JOURNAL_NAME)
            with open(path, encoding="utf-8") as fh:
                kept = [l for l in fh.read().splitlines() if '"type": "undone"' not in l]
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(kept) + "\n")
        if drop_taken_out:       # the user deleted the taken-back-out subtitles
            shutil.rmtree(os.path.join(old, apply_mod.UNDONE_DIR))
        lines, out = quiet()
        code = apply_mod.apply_plan(self.report, yes=True, out=out,
                                    now=NOW + datetime.timedelta(minutes=6))
        self.assertEqual(code, 0, "\n".join(lines))
        new = self.run_dir()
        self.assertNotEqual(new, old)
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".en.srt")))
        return old, new, before

    def assert_old_undo_changes_nothing(self, old, expect):
        everything = snapshot(self.tmp)
        lines, out = quiet()
        code = apply_mod.undo_run(old, yes=True, out=out)
        text = "\n".join(lines)
        self.assertEqual(code, 0, text)
        self.assertIn(expect, text)
        self.assertIn("moved again by a later clean-up", text)
        self.assertIn("Put back 0 items.", text)
        # the new run's subtitle and moved copy are untouched
        self.assertEqual({p: v for p, v in snapshot(self.tmp).items()
                          if not p.endswith(apply_mod.JOURNAL_NAME)},
                         {p: v for p, v in everything.items()
                          if not p.endswith(apply_mod.JOURNAL_NAME)})

    def test_undo_notes_what_it_put_back(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        self.apply()
        run = self.run_dir()
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        j = apply_mod.read_journal(run)
        self.assertEqual(j.undone, {m["i"] for m in j.moves})
        self.assertFalse(j.bad_lines)
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=False, out=out), 0)
        self.assertIn("0 items can be put back", "\n".join(lines))

    def test_undoing_the_old_run_after_a_redo_leaves_the_new_run_alone(self):
        old, new, before = self.redo_after_undo()
        self.assert_old_undo_changes_nothing(old, "now belong to a later clean-up run")
        # the new run still undoes completely
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(new, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_old_undo_list_without_notes_uses_the_taken_out_files(self):
        old, new, before = self.redo_after_undo(strip_notes=True)
        self.assert_old_undo_changes_nothing(old, "now belong to a later clean-up run")
        # with the newer run's list gone (and no notes), the taken-out file still protects it
        shutil.rmtree(new)
        self.strip_undone_notes(old)
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(old, yes=True, out=out), apply_mod.EXIT_ERROR)
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".en.srt")))
        self.assertIn("already taken back out", "\n".join(lines))

    # -- findings of the review of the undo fix -----------------------------------

    def strip_undone_notes(self, run):
        path = os.path.join(run, apply_mod.JOURNAL_NAME)
        with open(path, encoding="utf-8") as fh:
            kept = [l for l in fh.read().splitlines() if '"type": "undone"' not in l]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(kept) + "\n")

    def test_subtitle_stays_when_the_copy_it_came_from_is_gone(self):
        # Old-style undo (no notes), taken-out files deleted, run again, and the newer
        # run's folder deleted once the user was happy: the kept movie's only English
        # subtitle must not be taken out by the old run's undo.
        old, new, before = self.redo_after_undo(strip_notes=True, drop_taken_out=True)
        shutil.rmtree(new)
        lines, out = quiet()
        apply_mod.undo_run(old, yes=True, out=out)
        text = "\n".join(lines)
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".en.srt")), text)
        self.assertIn("stay next to the kept copies", text)
        self.assertFalse(os.path.isdir(os.path.join(old, apply_mod.UNDONE_DIR)))

    def test_subtitle_stays_when_the_copy_cannot_be_put_back(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        self.apply()
        run = self.run_dir()
        real_rename = os.rename

        def no_folder_back(src, dst):
            if os.path.basename(dst) == K720:
                raise OSError(13, "Permission denied")
            return real_rename(src, dst)
        lines, out = quiet()
        with mock.patch("plexfixer.tidy._EXCL", False), mock.patch.object(apply_mod.os, "rename", side_effect=no_folder_back):
            code = apply_mod.undo_run(run, yes=True, out=out)
        text = "\n".join(lines)
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".en.srt")), text)
        self.assertIn("left where it is: " + K1080 + "/" + K1080 + ".en.srt", text)
        self.assertIn("could not be put back, so this copied subtitle stays", text)
        self.assertNotIn("you can delete them", text)
        # once the folder can go back, a second undo finishes the job
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertFalse(os.path.exists(self.keeper(K1080 + ".en.srt")))

    def test_pending_copy_never_takes_a_different_file_with_the_same_name(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)

        def cut_off(src, dst, **kw):   # the run stops right after writing the intent
            raise KeyboardInterrupt
        with mock.patch.object(apply_mod.shutil, "copyfile", side_effect=cut_off):
            with self.assertRaises(KeyboardInterrupt):
                self.apply()
        run = self.run_dir()
        copy = [m for m in apply_mod.read_journal(run).moves if m.get("action") == "copy"]
        self.assertTrue(copy and copy[0].get("pending"))
        theirs = b"a subtitle from a downloader, a different size\n"
        write(self.keeper(K1080 + ".en.srt"), theirs)
        lines, out = quiet()
        apply_mod.undo_run(run, yes=True, out=out)
        with open(self.keeper(K1080 + ".en.srt"), "rb") as fh:
            self.assertEqual(fh.read(), theirs, "\n".join(lines))
        self.assertEqual(set(snapshot(self.lib)) - set(before), {K1080 + "/" + K1080 + ".en.srt"})

    def test_a_different_file_where_the_copy_was_is_never_taken(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        self.apply()
        run = self.run_dir()
        os.remove(self.keeper(K1080 + ".en.srt"))    # the user deleted the copied subtitle
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertIn("no longer where they were put", "\n".join(lines))
        theirs = SRT.replace(b"Hello", b"Hallo")       # later, their own same-size file
        write(self.keeper(K1080 + ".en.srt"), theirs)
        lines, out = quiet()
        apply_mod.undo_run(run, yes=True, out=out)
        with open(self.keeper(K1080 + ".en.srt"), "rb") as fh:
            self.assertEqual(fh.read(), theirs, "\n".join(lines))
        self.assertIn("missing or different now", "\n".join(lines))

    def test_copy_in_a_renamed_kept_folder_is_taken_out_once_the_name_is_back(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply()
        run = self.run_dir()
        tidy = os.path.join(self.lib, "Kung Fu Panda 3 (2016)")
        os.rename(self.keeper(), tidy)                # the user tidied the folder name
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertIn("no longer where they were put", "\n".join(lines))
        self.assertNotIn("already taken back out", "\n".join(lines))
        os.rename(tidy, self.keeper())                # and changed it back
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_subtitle_stays_while_its_copy_is_blocked_by_a_same_name_folder(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        self.apply()
        run = self.run_dir()
        # a new folder with the removed copy's name, with a different subtitle in it
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), b"x")
        lines, out = quiet()
        code = apply_mod.undo_run(run, yes=True, out=out)
        text = "\n".join(lines)
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        with open(self.keeper(K1080 + ".en.srt"), "rb") as fh:
            self.assertEqual(fh.read(), SRT, text)
        self.assertIn("for now, because the copy they came from cannot be put back yet", text)
        self.assertNotIn("no longer in this run's holding folder", text)

    def test_shared_folder_copy_stays_until_its_video_is_back(self):
        shutil.rmtree(self.lib)
        shared = os.path.join(self.lib, "Kung Fu Panda 3 (2016)")
        write(os.path.join(shared, K1080 + ".mp4"), b"v" * 3000)
        write(os.path.join(shared, K720 + ".mp4"), b"w" * 2000)
        write(os.path.join(shared, K720 + ".en.srt"), SRT)
        with open(KFP3_NFO, "rb") as fh:
            write(os.path.join(shared, K720 + ".nfo"), fh.read())
        self.plan()
        path = os.path.join(self.report, "plan.json")
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
        for op in plan["operations"]:
            if op.get("category") == "duplicate":
                op["status"] = "auto"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        before = snapshot(self.lib)
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        copied = os.path.join(shared, K1080 + ".en.srt")
        self.assertTrue(os.path.isfile(copied), text)
        run = self.run_dir()
        copy = [m for m in apply_mod.read_journal(run).moves if m.get("action") == "copy"]
        self.assertEqual(copy[0]["for_rel"], "Kung Fu Panda 3 (2016)/" + K720 + ".mp4")
        real_rename = os.rename

        def no_video_back(src, dst):
            if dst.endswith(K720 + ".mp4"):
                raise OSError(13, "Permission denied")
            return real_rename(src, dst)
        lines, out = quiet()
        with mock.patch("plexfixer.tidy._EXCL", False), mock.patch.object(apply_mod.os, "rename", side_effect=no_video_back):
            apply_mod.undo_run(run, yes=True, out=out)
        self.assertTrue(os.path.isfile(copied), "\n".join(lines))
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_older_undo_leaves_a_newer_runs_half_finished_copy(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()

        def disk_full(src, dst, **kw):
            with open(dst, "wb") as fh:
                fh.write(b"half")
            raise OSError(28, "No space left on device")
        with mock.patch.object(apply_mod.shutil, "copyfile", side_effect=disk_full):
            self.apply(categories=("duplicate",))      # run A: copy fails, entry abandoned
        older = self.run_dir()

        def cut_off(src, dst, **kw):
            with open(dst, "wb") as fh:
                fh.write(b"B's half-written copy")
            raise KeyboardInterrupt
        with mock.patch.object(apply_mod.shutil, "copyfile", side_effect=cut_off):
            with self.assertRaises(KeyboardInterrupt):
                apply_mod.apply_plan(self.report, yes=True, out=quiet()[1],
                                     now=NOW + datetime.timedelta(minutes=6),
                                     categories=("duplicate",))
        partial = self.keeper(K1080 + ".en.srt" + apply_mod.PARTIAL_SUFFIX)
        self.assertTrue(os.path.isfile(partial))
        lines, out = quiet()
        apply_mod.undo_run(older, yes=True, out=out)
        self.assertTrue(os.path.isfile(partial), "\n".join(lines))
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(self.run_dir(), yes=True, out=out), 0,
                         "\n".join(lines))
        self.assertFalse(os.path.exists(partial))

    def test_later_run_owning_a_name_with_no_file_is_not_claimed(self):
        old, new, before = self.redo_after_undo()
        os.remove(self.keeper(K1080 + ".en.srt"))    # the user deleted the newer run's copy
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(old, yes=False, out=out), 0)
        text = "\n".join(lines)
        self.assertNotIn("now belong to a later clean-up run", text)
        self.assertIn("already taken back out", text)

    def test_copy_moved_away_with_its_kept_copy_waits_for_that_run(self):
        # Run A copies a subtitle into the kept 1080p folder; a later 4K-only run moves
        # that whole folder away. Undoing A must not write the copy off for good.
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply(categories=("duplicate",))
        run = self.run_dir()
        newer = os.path.join(self.holding, "2026-11-07_21-30-00 cleanup")
        os.makedirs(newer)
        os.rename(self.keeper(), os.path.join(newer, K1080))
        header = dict(apply_mod.read_journal(run).header, created_at="2026-11-07T21:30:00")
        rec = {"i": 1, "rel": K1080, "hold_rel": K1080, "kind": "folder", "size": 0,
               "category": "duplicate", "reason": ""}
        jpath = os.path.join(newer, apply_mod.JOURNAL_NAME)
        with open(jpath, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(header) + "\n" + json.dumps(dict(rec, type="intent")) + "\n"
                     + json.dumps(dict(rec, type="move")) + "\n")
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertIn("moved away with their kept copy", "\n".join(lines))
        # the later run is undone: the kept folder comes back, with the copy in it
        os.rename(os.path.join(newer, K1080), self.keeper())
        with open(jpath, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "undone", "i": 1}) + "\n")
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_library_name_of_a_run_made_on_windows(self):
        j = apply_mod.Journal({"library": "M:\\Media\\Movies\\"}, [], [], "/x")
        self.assertEqual(apply_mod._library_name(j), "movies")

    def test_copy_whose_rename_reply_was_lost_is_recorded_and_undone(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        real_rename = os.rename

        def lost_reply(src, dst):
            real_rename(src, dst)
            if src.endswith(apply_mod.PARTIAL_SUFFIX):
                raise OSError(60, "Operation timed out")
        with mock.patch("plexfixer.tidy._EXCL", False), mock.patch.object(apply_mod.os, "rename", side_effect=lost_reply):
            code, text = self.apply()
        self.assertEqual(code, 0, text)
        run = self.run_dir()
        copies = [m for m in apply_mod.read_journal(run).moves if m.get("action") == "copy"]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].get("note"), "confirmed after an error")
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_half_finished_copy_left_by_a_failed_copy_is_taken_out_by_undo(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)

        def broken(src, dst, **kw):
            with open(dst, "wb") as fh:
                fh.write(b"half")
            raise OSError(28, "No space left on device")
        with mock.patch.object(apply_mod.shutil, "copyfile", side_effect=broken), \
                mock.patch.object(apply_mod, "_park", return_value=None):
            self.apply()
        partial = self.keeper(K1080 + ".en.srt" + apply_mod.PARTIAL_SUFFIX)
        self.assertTrue(os.path.isfile(partial))
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(self.run_dir(), yes=True, out=out), 0,
                         "\n".join(lines))
        self.assertFalse(os.path.exists(partial))
        self.assertEqual(snapshot(self.lib), before)

    def test_a_run_of_another_movie_folder_in_the_same_holding_folder_is_ignored(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply()
        run = self.run_dir()
        # a newer run of "Kids Movies" (next to Movies) that copied to the same name
        other = os.path.join(self.holding, "2026-11-07_21-30-00 cleanup")
        os.makedirs(other)
        kids = os.path.join(os.path.dirname(self.lib), "Kids Movies")
        with open(os.path.join(run, apply_mod.JOURNAL_NAME), encoding="utf-8") as fh:
            lines = [json.loads(l) for l in fh if l.strip()]
        lines[0].update(library=kids, created_at="2026-11-07T21:30:00",
                        run_dir=other)
        with open(os.path.join(other, apply_mod.JOURNAL_NAME), "w", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in lines))
        out_lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(out_lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_two_runs_in_the_same_second_are_told_apart(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply(categories=("duplicate",))
        first = self.run_dir()
        # the user deleted the copied subtitle and dragged the copy back by hand
        os.remove(self.keeper(K1080 + ".en.srt"))
        os.rename(os.path.join(first, K720), os.path.join(self.lib, K720))
        self.apply(categories=("duplicate",))         # same second: "... cleanup (2)"
        second = self.run_dir()
        self.assertTrue(second.endswith("(2)"), second)
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(second, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_item_inside_a_folder_a_newer_run_moved_is_reported_as_moved_again(self):
        self.plan()
        self.apply(categories=("junk", "sample"))
        old = self.run_dir()
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(old, yes=True, out=out), 0)
        # a newer run moved the whole Alien folder
        newer = os.path.join(self.holding, "2026-11-07_21-30-00 cleanup")
        os.makedirs(newer)
        os.rename(os.path.join(self.lib, "Alien (1979) 1080p"),
                  os.path.join(newer, "Alien (1979) 1080p"))
        header = dict(apply_mod.read_journal(old).header, created_at="2026-11-07T21:30:00")
        rec = {"i": 1, "rel": "Alien (1979) 1080p", "hold_rel": "Alien (1979) 1080p",
               "kind": "folder", "size": 0, "category": "junk", "reason": ""}
        with open(os.path.join(newer, apply_mod.JOURNAL_NAME), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(header) + "\n" + json.dumps(dict(rec, type="intent")) + "\n"
                     + json.dumps(dict(rec, type="move")) + "\n")
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(old, yes=False, out=out), 0)
        text = "\n".join(lines)
        self.assertIn("moved again by a later clean-up", text)
        self.assertNotIn("already back where they were", text)

    def test_items_gone_since_an_earlier_undo_are_not_called_back(self):
        old, new, before = self.redo_after_undo()
        shutil.rmtree(new)                            # the user emptied the newer run
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(old, yes=False, out=out), 0)
        text = "\n".join(lines)
        self.assertIn("have since been moved or deleted", text)
        self.assertNotIn("already back where they were", text)

    def test_damaged_list_of_another_run_does_not_stop_undo(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply()
        run = self.run_dir()
        other = os.path.join(self.holding, "someone else's")
        os.makedirs(other)
        with open(os.path.join(other, apply_mod.JOURNAL_NAME), "w", encoding="utf-8") as fh:
            fh.write('{"type": "header", "library": "x", "created_at": "2099-01-01T00:00:00"}\n'
                     '{"type": "move", "i": null}\n{"type": "intent", "i": "3a"}\n'
                     '{"type": "move", "i": 4, "rel": 5, "action": "copy", "lib_dst": 6}\n')
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)
        j = apply_mod.read_journal(other)
        self.assertEqual((len(j.bad_lines), j.moves), (3, []))

    def test_second_entry_with_the_same_number_is_reported(self):
        self.plan()
        self.apply()
        run = self.run_dir()
        path = os.path.join(run, apply_mod.JOURNAL_NAME)
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(lines[-1] + "\n")
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=False, out=out), apply_mod.EXIT_ERROR)
        self.assertIn("could not be read", "\n".join(lines))

    def test_notes_after_a_half_written_line_start_on_a_new_line(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        self.apply()
        run = self.run_dir()
        with open(os.path.join(run, apply_mod.JOURNAL_NAME), "a", encoding="utf-8") as fh:
            fh.write('{"type": "mo')                  # cut off mid-line, no newline
        lines, out = quiet()
        apply_mod.undo_run(run, yes=True, out=out)
        j = apply_mod.read_journal(run)
        self.assertEqual(j.undone, {m["i"] for m in j.moves})
        self.assertEqual(j.bad_lines, ['{"type": "mo'])

    def test_old_undo_list_without_notes_or_taken_out_files_defers_to_the_newer_run(self):
        old, new, before = self.redo_after_undo(strip_notes=True, drop_taken_out=True)
        self.assert_old_undo_changes_nothing(old, "now belong to a later clean-up run")
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(new, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), before)

    def test_a_same_size_file_after_an_old_undo_is_left_alone(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        self.apply()
        run = self.run_dir()
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0)
        path = os.path.join(run, apply_mod.JOURNAL_NAME)
        with open(path, encoding="utf-8") as fh:
            kept = [l for l in fh.read().splitlines() if '"type": "undone"' not in l]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(kept) + "\n")
        write(self.keeper(K1080 + ".en.srt"), SRT)       # the user put one there by hand
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".en.srt")))

    def test_undo_still_puts_back_when_the_undo_list_is_read_only(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        before = snapshot(self.lib)
        self.apply()
        run = self.run_dir()
        path = os.path.join(run, apply_mod.JOURNAL_NAME)
        os.chmod(path, 0o444)
        lines, out = quiet()
        try:
            apply_mod.undo_run(run, yes=True, out=out)
        finally:
            os.chmod(path, 0o644)
        self.assertEqual(snapshot(self.lib), before)
        self.assertIn("could not be updated", "\n".join(lines))
        self.assertNotIn("Do not run undo", "\n".join(lines))

    def test_changed_copied_subtitle_is_left_alone_by_undo(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        self.plan()
        self.apply()
        write(self.keeper(K1080 + ".en.srt"), b"edited by the user afterwards, so it is a different size now")
        lines, out = quiet()
        code = apply_mod.undo_run(self.run_dir(), yes=True, out=out)
        self.assertEqual(code, apply_mod.EXIT_ERROR)
        self.assertTrue(os.path.isfile(self.keeper(K1080 + ".en.srt")))
        self.assertIn("changed since", "\n".join(lines))

    def test_target_names(self):
        sub = {"relpath": "A 720p/A 720p.eng.forced.srt", "sub_lang": "en", "sub_flags": ["forced"]}
        self.assertEqual(apply_mod._sub_target_name(sub, "A 2160p", ["A 720p"]),
                         "A 2160p.eng.forced.srt")
        sub = {"relpath": "A 720p/Subs/2_English (SDH).srt", "sub_lang": "en", "sub_flags": ["sdh"]}
        self.assertEqual(apply_mod._sub_target_name(sub, "A 2160p", ["A 720p"]), "A 2160p.en.sdh.srt")
        sub = {"relpath": "A 720p/Subs/Hunganan.SRT", "sub_lang": None, "sub_flags": []}
        self.assertEqual(apply_mod._sub_target_name(sub, "A 2160p", ["A 720p"]),
                         "A 2160p.Hunganan.srt")

    def test_limit_counts_items_and_keeps_their_subtitle_copies(self):
        write(os.path.join(self.lib, K720, K720 + ".en.srt"), SRT)
        write(os.path.join(self.lib, K720, K720 + ".fr.srt"), SRT + b"fr")
        self.plan()
        _p, plan = apply_mod.load_plan(self.report)
        pre = apply_mod.preflight(plan, os.path.abspath(self.lib),
                                  apply_mod.make_run_dir(self.holding, NOW),
                                  apply_mod.select_ops(plan))
        dup = next(i for i, m in enumerate(pre.ready) if m.relpath == K720)
        before = len([m for m in pre.ready[:dup] if m.action != "copy"])
        if before:                       # stopping just before it leaves its copies out too
            short = apply_mod.limit_moves(pre.ready, before)
            self.assertNotIn(K720, [m.relpath for m in short])
            self.assertFalse([m for m in short if m.action == "copy"])
        upto = apply_mod.limit_moves(pre.ready, before + 1)
        self.assertEqual([m.action for m in upto[-3:]], ["copy", "copy", "move"])
        self.assertEqual(upto[-1].relpath, K720)
        self.assertEqual(len(apply_mod.limit_moves(pre.ready, None)), len(pre.ready))

    def test_cli_option_turns_it_off(self):
        args = cli.build_parser().parse_args(["apply", "r", "--no-subtitle-copy"])
        self.assertFalse(args.copy_subs)
        args = cli.build_parser().parse_args(["apply", "r"])
        self.assertTrue(args.copy_subs)


class CliTests(ApplyTestBase):
    def run_cli(self, *args):
        env = dict(os.environ)
        return subprocess.run([sys.executable, "-m", "plexfixer"] + list(args), cwd=PROJECT,
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=120)

    def test_cli_dry_run_then_limit_then_undo(self):
        before = snapshot(self.lib)
        r = self.run_cli("apply", self.report)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dry run", r.stdout)
        self.assertEqual(snapshot(self.lib), before)
        r = self.run_cli("apply", self.report, "--limit", "2", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run = self.run_dirs()[0]
        r = self.run_cli("undo", run, "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(snapshot(self.lib), before)

    def test_cli_bad_report_folder(self):
        r = self.run_cli("apply", os.path.join(self.tmp, "nope"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("No plan.json", r.stderr)


if __name__ == "__main__":
    unittest.main()
