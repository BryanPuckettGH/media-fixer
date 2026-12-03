"""The tidy-up renames files and folders whose names only change capitals.

A Mac drive ignores case: "HEAT (1995).MKV" and "Heat (1995).mkv" are the same name to
it, so asking it for the new name finds the file itself. The tidy-up used to call that
"something is already at the new name" and left the movie in every plan. Now the rename
goes in two steps through "<name>.pf-tmp"; both steps are on the undo list, and undo
also recovers a run that stopped between the two steps.

These tests need a drive that ignores case (the Mac default); elsewhere they are skipped.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from plexfixer import cli
from plexfixer import tidy as tidy_mod

from tests.test_apply import KFP3_NFO, make_plan, quiet, write


def _ignores_case(folder: str) -> bool:
    probe = os.path.join(folder, "CaseProbe")
    with open(probe, "w", encoding="utf-8"):
        pass
    try:
        return os.path.exists(os.path.join(folder, "caseprobe"))
    finally:
        os.remove(probe)


class _Crash(BaseException):
    """Stands for the app being killed in the middle of a rename."""


HEAT_DIR = "Heat (1995) [1080p]"
HEAT_OLD = HEAT_DIR + "/HEAT (1995) [1080p].MKV"
HEAT_NEW = HEAT_DIR + "/Heat (1995) [1080p].mkv"
# The .nfo says "Kung Fu Panda 3": the lower-case folder and files get capitals.
KFP_OLD_DIR = "kung fu panda 3 (2016) [720p]"
KFP_NEW_DIR = "Kung Fu Panda 3 (2016) [720p]"


class CaseRenameBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-case-")
        if not _ignores_case(self.tmp):
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.skipTest("this drive tells capitals apart; no two-step rename is needed")
        self.lib = os.path.join(self.tmp, "share", "Movies")
        self.report = os.path.join(self.tmp, "report")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build_heat(self):
        write(os.path.join(self.lib, *HEAT_OLD.split("/")), b"h" * 3000)

    def build_kfp(self):
        with open(KFP3_NFO, "rb") as fh:
            nfo = fh.read()
        folder = os.path.join(self.lib, KFP_OLD_DIR)
        write(os.path.join(folder, KFP_OLD_DIR + ".mp4"), b"k" * 3000)
        write(os.path.join(folder, KFP_OLD_DIR + ".nfo"), nfo)
        write(os.path.join(folder, "Subs", "English.srt"), b"s" * 40)

    def plan(self):
        self.holding = make_plan(self.lib, self.report)
        with open(os.path.join(self.report, "plan.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def tidy(self):
        lines, out = quiet()
        code = tidy_mod.tidy_plan(self.report, yes=True, out=out)
        return code, "\n".join(lines)

    def run_dir(self):
        runs = sorted(d for d in os.listdir(self.holding) if " tidy" in d)
        return os.path.join(self.holding, runs[-1])

    def undo(self):
        lines, out = quiet()
        code = tidy_mod.undo_tidy(self.run_dir(), yes=True, out=out)
        return code, "\n".join(lines)

    def names(self, rel=""):
        """Exact names on the drive (os.listdir keeps their capitals)."""
        return sorted(os.listdir(os.path.join(self.lib, *rel.split("/"))) if rel
                      else os.listdir(self.lib))

    def tree(self):
        out = []
        for dirpath, dirnames, filenames in os.walk(self.lib):
            for n in dirnames + filenames:
                out.append(os.path.relpath(os.path.join(dirpath, n), self.lib))
        return sorted(out)

    def journal(self):
        with open(os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]


class FileCaseRename(CaseRenameBase):
    def test_plan_asks_for_the_case_change(self):
        self.build_heat()
        plan = self.plan()
        moves = {o["src"]: o["dst"] for o in plan["operations"] if o["op"] == "move"}
        self.assertEqual(moves, {HEAT_OLD: HEAT_NEW})

    def test_apply_and_undo(self):
        self.build_heat()
        self.plan()
        before = self.tree()
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.names(HEAT_DIR), ["Heat (1995) [1080p].mkv"])
        steps = [e for e in self.journal() if e.get("type") == "intent"]
        self.assertEqual([(e["action"], e["rel"], e["dst"]) for e in steps],
                         [("move_tmp", HEAT_OLD, HEAT_OLD + ".pf-tmp"),
                          ("move", HEAT_OLD + ".pf-tmp", HEAT_NEW)])
        # the history counts one renamed file
        info = cli._tidy_run(self.run_dir(), os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL))
        self.assertEqual((info["renamed"], info["movies"]), (1, 1))
        # a new scan plans nothing more
        plan = self.plan()
        self.assertEqual([o for o in plan["operations"] if o["op"] == "move"], [])
        # the undo preview shows one rename, straight back to the old name
        details = {}
        code = tidy_mod.undo_tidy(self.run_dir(), yes=False, out=quiet()[1], details=details)
        self.assertEqual(code, 0)
        self.assertEqual(details["summary"]["files"], 1)
        self.assertEqual([(i["src"], i["dst"]) for i in details["preview_items"]],
                         [(HEAT_NEW, HEAT_OLD)])
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.names(HEAT_DIR), ["HEAT (1995) [1080p].MKV"])
        info = cli._tidy_run(self.run_dir(), os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL))
        self.assertTrue(info["undone"])

    def test_crash_between_the_two_steps_is_undone(self):
        self.build_heat()
        self.plan()
        before = self.tree()
        real = tidy_mod._rename

        def crash_on_second(src, dst):
            if src.endswith(tidy_mod.TMP_SUFFIX):
                raise _Crash()
            return real(src, dst)
        with mock.patch.object(tidy_mod, "_rename", side_effect=crash_on_second):
            with self.assertRaises(_Crash):
                self.tidy()
        self.assertEqual(self.names(HEAT_DIR), ["HEAT (1995) [1080p].MKV.pf-tmp"])
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.tree(), before)
        # running undo again changes nothing
        self.undo()
        self.assertEqual(self.tree(), before)

    def test_failed_second_step_takes_the_old_name_back(self):
        self.build_heat()
        self.plan()
        before = self.tree()
        real = tidy_mod._rename
        calls = []

        def refuse_second(src, dst):
            calls.append((src, dst))
            if src.endswith(tidy_mod.TMP_SUFFIX) and not dst.endswith("MKV"):
                raise PermissionError(13, "Permission denied", dst)
            return real(src, dst)
        with mock.patch.object(tidy_mod, "_rename", side_effect=refuse_second):
            code, text = self.tidy()
        self.assertNotEqual(code, 0)
        self.assertEqual(self.tree(), before)           # no ".pf-tmp" name is left
        code, text = self.undo()
        self.assertEqual(self.tree(), before)

    def test_something_at_the_temporary_name_keeps_the_names(self):
        self.build_heat()
        write(os.path.join(self.lib, HEAT_DIR, "HEAT (1995) [1080p].MKV.pf-tmp"), b"x")
        self.plan()
        before = self.tree()
        code, text = self.tidy()
        self.assertIn("temporary name", text)
        self.assertEqual(self.tree(), before)


class FolderCaseRename(CaseRenameBase):
    def test_apply_and_undo(self):
        self.build_kfp()
        plan = self.plan()
        layout = {l["unit_id"]: l["target_folder"] for l in plan["layout"]}
        self.assertEqual(list(layout.values()), [KFP_NEW_DIR])
        before = self.tree()
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.names(), [KFP_NEW_DIR])
        self.assertEqual(self.names(KFP_NEW_DIR),
                         [KFP_NEW_DIR + ".en.srt", KFP_NEW_DIR + ".mp4", KFP_NEW_DIR + ".nfo"])
        dirsteps = [(e["rel"], e["dst"]) for e in self.journal()
                    if e.get("type") == "intent" and e["action"] == "dirmove"]
        self.assertEqual(dirsteps, [(KFP_OLD_DIR, KFP_OLD_DIR + ".pf-tmp"),
                                    (KFP_OLD_DIR + ".pf-tmp", KFP_NEW_DIR)])
        plan = self.plan()
        self.assertEqual([o for o in plan["operations"] if o["op"] in ("move", "mkdir")], [])
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.names(), [KFP_OLD_DIR])

    def test_only_the_folder_changes(self):
        """The files already have the right names: only the folder is renamed."""
        with open(KFP3_NFO, "rb") as fh:
            nfo = fh.read()
        folder = os.path.join(self.lib, KFP_OLD_DIR)
        write(os.path.join(folder, KFP_NEW_DIR + ".mp4"), b"k" * 3000)
        write(os.path.join(folder, KFP_NEW_DIR + ".nfo"), nfo)
        plan = self.plan()
        moves = [o for o in plan["operations"] if o["op"] == "move"]
        self.assertEqual(len(moves), 2)
        before = self.tree()
        code, text = self.tidy()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.names(), [KFP_NEW_DIR])
        self.assertEqual(self.names(KFP_NEW_DIR), [KFP_NEW_DIR + ".mp4", KFP_NEW_DIR + ".nfo"])
        acts = [e["action"] for e in self.journal() if e.get("type") == "intent"]
        self.assertEqual(acts, ["dirmove", "dirmove"])
        # the history counts the folder rename, so the run is not shown as empty
        info = cli._tidy_run(self.run_dir(), os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL))
        self.assertEqual((info["items"], info["renamed"], info["movies"]), (1, 1, 1))
        plan = self.plan()
        self.assertEqual([o for o in plan["operations"] if o["op"] in ("move", "mkdir")], [])
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.names(), [KFP_OLD_DIR])
        info = cli._tidy_run(self.run_dir(), os.path.join(self.run_dir(), tidy_mod.TIDY_JOURNAL))
        self.assertTrue(info["undone"])

    def test_crash_between_the_folder_steps_is_undone(self):
        self.build_kfp()
        self.plan()
        before = self.tree()
        real = tidy_mod._rename

        def crash(src, dst):
            if src.endswith(tidy_mod.TMP_SUFFIX) and os.path.isdir(src):
                raise _Crash()
            return real(src, dst)
        with mock.patch.object(tidy_mod, "_rename", side_effect=crash):
            with self.assertRaises(_Crash):
                self.tidy()
        self.assertEqual(self.names(), [KFP_OLD_DIR + ".pf-tmp"])
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.tree(), before)

    def test_crash_after_the_folder_during_the_files_is_undone(self):
        self.build_kfp()
        self.plan()
        before = self.tree()
        real = tidy_mod._rename

        def crash(src, dst):
            if src.endswith(".mp4" + tidy_mod.TMP_SUFFIX):
                raise _Crash()
            return real(src, dst)
        with mock.patch.object(tidy_mod, "_rename", side_effect=crash):
            with self.assertRaises(_Crash):
                self.tidy()
        self.assertEqual(self.names(), [KFP_NEW_DIR])
        code, text = self.undo()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.tree(), before)


if __name__ == "__main__":
    unittest.main()
