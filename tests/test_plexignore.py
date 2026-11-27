"""Tests for the .plexignore that keeps Plex out of a holding folder inside the library.

Audit H4: when the movie folder is the top of a drive, cli.holding_dir_for plans the
holding folder inside it. Plex Fixer's own scan skips that folder by name, but Plex skips
only what a .plexignore lists, so the copies held there would show up in Plex again.

- apply and tidy refuse such a holding folder (check_locations), so nothing is made there.
- Should a holding folder inside the library ever be used (plexfixer.tv allows it at the
  top of a drive), apply and tidy first give it a .plexignore with "*" (write_plexignore).
  An existing .plexignore is never replaced, and undo, history and the scan do not mind it.
- A holding folder next to the movie folder (the normal case) gets nothing new.

The top of a drive is simulated: os.path.ismount says yes for one temp folder. Everything
happens in temp folders; nothing here touches a real drive.
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from plexfixer import apply as apply_mod
from plexfixer import cli
from plexfixer import tidy as tidy_mod
from plexfixer.fsview import RealFS
from plexfixer.models import Settings, to_jsonable
from plexfixer.scan import scan_library
from tests.test_apply import build_library, make_plan, quiet, snapshot, write
from tests.test_cli import run_main
from tests.test_tidy import build_library as build_tidy_library

DUP = "Kung Fu Panda 3 (2016) 720p"      # test_apply's library: the copy stage 1 moves away
NOW = datetime.datetime(2026, 11, 26, 21, 0, 0)
LATER = datetime.datetime(2026, 11, 26, 21, 30, 0)
HOLDING = Settings().holding_dirname
COMMENT = "# Plex Fixer holding folder: Plex should not scan this"
REAL_CHECK = apply_mod.check_locations


def drive_root(folder):
    """A patch (with-block or start/stop) under which os.path.ismount says `folder` is the
    top of a drive. Every other path gets the real answer."""
    real = os.path.ismount
    top = os.path.realpath(folder)
    return mock.patch("os.path.ismount",
                      side_effect=lambda path: os.path.realpath(path) == top or real(path))


def plan_drive_root(lib, report):
    """test_apply.make_plan (fake video checks), with the holding folder where a scan of
    the top of a drive plans it: inside the movie folder."""
    make_plan(lib, report)
    with drive_root(lib):
        holding = cli.holding_dir_for(lib, Settings())
    path = os.path.join(report, "plan.json")
    with open(path, encoding="utf-8") as fh:
        plan = json.load(fh)
    plan["holding_dir"] = holding
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(plan, fh)
    return holding


def tv_rule(plan, library, holding):
    """check_locations as plexfixer.tv has it: the holding folder that a scan of the top
    of a drive plans may be inside the library. Use it under drive_root()."""
    planned = cli.holding_dir_for(library, Settings())
    if apply_mod._strictly_inside(holding, library) and \
            apply_mod._fold(holding) == apply_mod._fold(planned):
        return
    REAL_CHECK(plan, library, holding)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def plexignores(root):
    """Every .plexignore below root."""
    return sorted(os.path.join(folder, name) for folder, _dirs, files in os.walk(root)
                  for name in files if name == apply_mod.PLEXIGNORE_NAME)


def outside(holding_snapshot):
    """A library snapshot without the holding folder inside it."""
    return {k: v for k, v in holding_snapshot.items() if not k.startswith(HOLDING + "/")}


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="plexfixer-plexignore-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.report = os.path.join(self.tmp, "report")

    def apply(self, now=NOW, **kw):
        lines, out = quiet()
        code = apply_mod.apply_plan(self.report, yes=True, now=now, out=out, **kw)
        return code, "\n".join(lines)

    def tidy(self, now=NOW):
        lines, out = quiet()
        code = tidy_mod.tidy_plan(self.report, yes=True, now=now, out=out)
        return code, "\n".join(lines)


# ---------------------------------------------------------------------------
# The movie engine today: a holding folder inside the movie folder is refused
# ---------------------------------------------------------------------------

class DriveRootTests(TempCase):
    def test_scan_plans_the_holding_folder_inside_and_skips_what_is_in_it(self):
        lib = os.path.join(self.tmp, "Movies")
        write(os.path.join(lib, "Alien (1979)", "Alien (1979).mkv"), b"a" * 4000)
        # what a run there would leave: a .plexignore and a held copy in a run folder
        write(os.path.join(lib, HOLDING, apply_mod.PLEXIGNORE_NAME),
              apply_mod.PLEXIGNORE_TEXT.encode("utf-8"))
        write(os.path.join(lib, HOLDING, "2026-11-26_20-00-00 cleanup", "Alien (1979) 720p",
                           "Alien (1979) 720p.mkv"), b"h" * 3000)
        before = snapshot(lib)
        with drive_root(lib):
            code, _out, err = run_main(["scan", lib, "--no-probe", "--no-open", "--out",
                                        self.report, "--cache-dir",
                                        os.path.join(self.tmp, "cache")])
        self.assertEqual(code, 0, err)
        self.assertEqual(snapshot(lib), before)              # the scan writes nothing
        with open(os.path.join(self.report, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertEqual(plan["holding_dir"], os.path.join(lib, HOLDING))
        scan = plan["scan"]
        self.assertIn([HOLDING, "Plex Fixer holding folder"],
                      [[d["relpath"], d["reason"]] for d in scan["skipped_dirs"]])
        seen = json.dumps(dict(scan, skipped_dirs=[]), ensure_ascii=False)
        self.assertNotIn(HOLDING, seen)                      # nothing from inside it
        self.assertNotIn(apply_mod.PLEXIGNORE_NAME, seen)
        self.assertEqual(len(scan["units"]), 1)              # only Alien (1979) itself
        self.assertNotIn(HOLDING, json.dumps(plan["operations"], ensure_ascii=False))

    def test_apply_and_tidy_refuse_it_and_make_nothing(self):
        lib = build_library(self.tmp)
        holding = plan_drive_root(lib, self.report)
        self.assertEqual(holding, os.path.join(lib, HOLDING))
        before = snapshot(self.tmp)
        runs = {"apply": apply_mod.apply_plan, "tidy": tidy_mod.tidy_plan}
        with drive_root(lib):
            for name, run in runs.items():
                for yes in (False, True):
                    with self.subTest(command=name, yes=yes):
                        lines, out = quiet()
                        with self.assertRaises(apply_mod.ApplyError) as ctx:
                            run(self.report, yes=yes, now=NOW, out=out)
                        self.assertIn("inside the movie folder", str(ctx.exception))
        self.assertFalse(os.path.lexists(holding))
        self.assertEqual(snapshot(self.tmp), before)         # no folder, no .plexignore


# ---------------------------------------------------------------------------
# write_plexignore / protect_holding
# ---------------------------------------------------------------------------

class WritePlexignoreTests(TempCase):
    def setUp(self):
        super().setUp()
        self.lib = os.path.join(self.tmp, "Movies")
        self.holding = os.path.join(self.lib, HOLDING)
        os.makedirs(self.holding)
        self.path = os.path.join(self.holding, ".plexignore")

    def test_inside_the_library_it_gets_star_and_the_comment(self):
        self.assertEqual(apply_mod.PLEXIGNORE_NAME, ".plexignore")
        self.assertEqual(apply_mod.write_plexignore(self.holding, self.lib), self.path)
        text = read(self.path)
        self.assertEqual(text, apply_mod.PLEXIGNORE_TEXT)
        lines = text.splitlines()
        self.assertEqual(lines[0], COMMENT)
        self.assertIn("*", lines)            # every file next to it
        self.assertIn("*/*", lines)          # and everything in the run folders below it
        self.assertTrue(all(line == COMMENT or not line.startswith("#") for line in lines))
        with open(self.path, "rb") as fh:
            self.assertNotIn(b"\r", fh.read())

    def test_a_library_reached_through_a_link_counts_as_the_same_folder(self):
        link = os.path.join(self.tmp, "Movies link")
        os.symlink(self.lib, link)
        self.assertEqual(apply_mod.write_plexignore(os.path.join(link, HOLDING), self.lib),
                         os.path.join(link, HOLDING, ".plexignore"))
        self.assertEqual(read(self.path), apply_mod.PLEXIGNORE_TEXT)

    def test_an_existing_one_is_never_replaced(self):
        mine = "# my own rules\n*.iso\n"
        write(self.path, mine.encode("utf-8"))
        self.assertIsNone(apply_mod.write_plexignore(self.holding, self.lib))
        self.assertEqual(read(self.path), mine)
        os.remove(self.path)
        os.mkdir(self.path)                  # a folder of that name
        self.assertIsNone(apply_mod.write_plexignore(self.holding, self.lib))
        self.assertTrue(os.path.isdir(self.path))
        os.rmdir(self.path)
        target = os.path.join(self.tmp, "somewhere else")
        os.symlink(target, self.path)        # a link (pointing nowhere): not followed
        self.assertIsNone(apply_mod.write_plexignore(self.holding, self.lib))
        self.assertTrue(os.path.islink(self.path))
        self.assertFalse(os.path.lexists(target))

    def test_outside_the_library_nothing_is_written(self):
        next_to = os.path.join(self.tmp, HOLDING)            # the normal place
        os.makedirs(next_to)
        self.assertIsNone(apply_mod.write_plexignore(next_to, self.lib))
        self.assertEqual(os.listdir(next_to), [])
        # never into the movie folder itself, nor into a folder that holds it
        self.assertIsNone(apply_mod.write_plexignore(self.lib, self.lib))
        self.assertIsNone(apply_mod.write_plexignore(self.tmp, self.lib))
        self.assertIsNone(apply_mod.write_plexignore(os.path.join(self.tmp, "gone", HOLDING),
                                                     self.lib))
        self.assertEqual(plexignores(self.tmp), [])

    def test_a_failed_write_leaves_nothing_behind(self):
        with mock.patch.object(apply_mod.os, "fsync",
                               side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                apply_mod.write_plexignore(self.holding, self.lib)
        self.assertFalse(os.path.lexists(self.path))         # so the next run tries again
        self.assertEqual(apply_mod.write_plexignore(self.holding, self.lib), self.path)
        self.assertEqual(read(self.path), apply_mod.PLEXIGNORE_TEXT)

    def test_protect_holding_says_so_once_and_stops_when_it_cannot_write(self):
        with mock.patch.object(apply_mod, "write_plexignore",
                               side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(apply_mod.ApplyError) as ctx:
                apply_mod.protect_holding(self.holding, self.lib, out=quiet()[1])
        self.assertIn(".plexignore", str(ctx.exception))
        self.assertIn("Nothing was moved", str(ctx.exception))
        lines, out = quiet()
        apply_mod.protect_holding(self.holding, self.lib, out=out)
        self.assertEqual(len(lines), 1)
        self.assertIn(".plexignore", lines[0])
        lines, out = quiet()
        apply_mod.protect_holding(self.holding, self.lib, out=out)     # already there
        apply_mod.protect_holding(os.path.join(self.tmp, HOLDING), self.lib, out=out)
        self.assertEqual(lines, [])


# ---------------------------------------------------------------------------
# Runs in a holding folder inside the library (check_locations as plexfixer.tv has it)
# ---------------------------------------------------------------------------

class InsideHoldingRunTests(TempCase):
    def setUp(self):
        super().setUp()
        for module in (apply_mod, tidy_mod):        # tidy imported check_locations by name
            patcher = mock.patch.object(module, "check_locations", side_effect=tv_rule)
            patcher.start()
            self.addCleanup(patcher.stop)

    def library(self, builder):
        lib = builder(self.tmp)
        patcher = drive_root(lib)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lib = lib
        self.holding = plan_drive_root(lib, self.report)
        self.assertEqual(self.holding, os.path.join(lib, HOLDING))
        self.plexignore = os.path.join(self.holding, ".plexignore")
        return snapshot(lib)

    def runs(self, suffix):
        return sorted(os.path.join(self.holding, d) for d in os.listdir(self.holding)
                      if d.endswith(suffix))

    def test_apply_writes_it_before_anything_goes_in(self):
        self.library(build_library)
        seen = []
        real_run_moves = apply_mod.run_moves

        def run_moves(moves, run_dir, *args, **kw):
            seen.append((sorted(os.listdir(self.holding)), read(self.plexignore)))
            return real_run_moves(moves, run_dir, *args, **kw)
        with mock.patch.object(apply_mod, "run_moves", side_effect=run_moves):
            code, text = self.apply()
        self.assertEqual(code, 0, text)
        self.assertEqual(seen, [([".plexignore", apply_mod.README_NAME],
                                 apply_mod.PLEXIGNORE_TEXT)])   # no run folder yet
        self.assertIn(".plexignore", text)
        run_dir, = self.runs(" cleanup")
        self.assertTrue(os.path.isdir(os.path.join(run_dir, DUP)))   # held below it
        self.assertFalse(os.path.lexists(os.path.join(self.lib, DUP)))
        self.assertEqual(plexignores(self.tmp), [self.plexignore])  # only there

    def test_undo_and_a_new_scan_do_not_mind_it(self):
        before = self.library(build_library)
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        # a new scan does not see the held copies (or the .plexignore)
        scan = to_jsonable(scan_library(RealFS(self.lib), Settings()))
        self.assertIn(HOLDING, [d["relpath"] for d in scan["skipped_dirs"]])
        seen = json.dumps(dict(scan, skipped_dirs=[]), ensure_ascii=False)
        self.assertNotIn(HOLDING, seen)
        self.assertNotIn(".plexignore", seen)
        # undo puts everything back and lists nothing as left in the holding folder
        run_dir, = self.runs(" cleanup")
        lines, out = quiet()
        details = {}
        code = apply_mod.undo_run(run_dir, yes=True, out=out, details=details)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertNotIn("Still in the holding folder", "\n".join(lines))
        self.assertEqual(details["left_in_holding"], [])
        self.assertEqual(details["summary"]["left_in_holding"], 0)
        self.assertEqual(outside(snapshot(self.lib)), before)
        self.assertEqual(read(self.plexignore), apply_mod.PLEXIGNORE_TEXT)   # never deleted
        # running undo again is still clean
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run_dir, yes=True, out=out), 0, "\n".join(lines))

    def test_tidy_writes_it_and_undo_of_the_tidy_up_is_not_blocked(self):
        before = self.library(build_tidy_library)
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        self.assertEqual(read(self.plexignore), apply_mod.PLEXIGNORE_TEXT)
        self.assertIn(".plexignore", text)
        run_dir, = self.runs(" tidy")
        self.assertNotEqual(outside(snapshot(self.lib)), before)
        lines, out = quiet()
        code = tidy_mod.undo_tidy(run_dir, yes=True, out=out)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertEqual(outside(snapshot(self.lib)), before)
        self.assertEqual(read(self.plexignore), apply_mod.PLEXIGNORE_TEXT)

    def test_a_later_run_keeps_the_file_and_history_lists_only_runs(self):
        self.library(build_library)
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        st = os.stat(self.plexignore)
        plan_drive_root(self.lib, self.report)          # a fresh scan, then the tidy-up
        code, text = self.tidy(now=LATER)
        self.assertEqual(code, 0, text)
        self.assertNotIn(".plexignore", text)            # nothing new to say
        again = os.stat(self.plexignore)
        self.assertEqual((again.st_ino, again.st_mtime_ns, again.st_size),
                         (st.st_ino, st.st_mtime_ns, st.st_size))
        runs = cli.collect_runs(self.holding, self.lib)
        self.assertEqual(sorted(r["kind"] for r in runs), ["cleanup", "tidy"])
        self.assertNotIn(".plexignore", [r["name"] for r in runs])
        self.assertTrue(all(os.path.isdir(r["run_dir"]) for r in runs))

    def test_the_users_own_plexignore_is_left_as_it_is(self):
        self.library(build_library)
        mine = "# my own rules\n*/*\n"
        write(self.plexignore, mine.encode("utf-8"))
        code, text = self.apply()
        self.assertEqual(code, 0, text)
        self.assertEqual(read(self.plexignore), mine)
        self.assertNotIn(".plexignore", text)

    def cannot_write(self, builder, run):
        """The run stops before anything moves when the .plexignore cannot be written."""
        before = self.library(builder)
        with mock.patch.object(apply_mod, "write_plexignore",
                               side_effect=OSError(30, "Read-only file system")):
            with self.assertRaises(apply_mod.ApplyError) as ctx:
                run()
        self.assertIn(".plexignore", str(ctx.exception))
        self.assertIn("Read-only file system", str(ctx.exception))
        self.assertEqual(outside(snapshot(self.lib)), before)        # nothing moved or renamed
        self.assertEqual(os.listdir(self.holding), [])                # no run folder, no README

    def test_no_clean_up_starts_when_it_cannot_be_written(self):
        self.cannot_write(build_library, self.apply)

    def test_no_tidy_up_starts_when_it_cannot_be_written(self):
        self.cannot_write(build_tidy_library, self.tidy)


# ---------------------------------------------------------------------------
# The normal case: the holding folder next to the movie folder gets nothing new
# ---------------------------------------------------------------------------

class NormalHoldingTests(TempCase):
    def test_apply_tidy_and_undo_write_no_plexignore(self):
        lib = build_library(self.tmp)
        holding = make_plan(lib, self.report)
        self.assertEqual(os.path.dirname(holding), os.path.dirname(lib))
        code, applied = self.apply()
        self.assertEqual(code, 0, applied)
        make_plan(lib, self.report)                     # a fresh scan, then the tidy-up
        code, tidied = self.tidy(now=LATER)
        self.assertEqual(code, 0, tidied)
        self.assertNotIn(".plexignore", applied + tidied)
        self.assertTrue(os.path.isdir(holding))
        for run_dir in sorted(os.path.join(holding, d) for d in os.listdir(holding)
                              if os.path.isdir(os.path.join(holding, d)))[::-1]:
            lines, out = quiet()
            undo = tidy_mod.undo_tidy if tidy_mod.is_tidy_run(run_dir) else apply_mod.undo_run
            self.assertEqual(undo(run_dir, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(plexignores(self.tmp), [])
        files = sorted(n for n in os.listdir(holding)
                       if not os.path.isdir(os.path.join(holding, n)))
        self.assertEqual(files, [apply_mod.README_NAME])


if __name__ == "__main__":
    unittest.main()
