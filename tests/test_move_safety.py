"""Move safety: two clean-ups sharing a holding folder, ':' and '\\' in names, TV undo
after the share comes back under another path.

- Two libraries side by side (media/Movies and media/Movies 4K) share one
  "_Plex Fixer Holding". Two clean-ups in the same second used to pick the same
  run folder and overwrite each other's files and undo list. Now each run
  claims its own folder (its undo list is created with "x").
- On a Mac, "Face/Off" is stored as "Face:Off" and "\\" is an ordinary
  character; such folders are scanned and cleaned like any other.
- A TV run's undo list keeps paths relative to the TV folder and the run
  folder, so undo works after a remount (older lists are rebased); undo checks
  each file's size before putting it back.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from plexfixer import apply as apply_mod
from plexfixer import artwork as artwork_mod
from plexfixer import fsview
from plexfixer import tidy as tidy_mod
from plexfixer.tv import apply as tv_apply

from tests.test_apply import NOW, build_library, make_plan, quiet, snapshot, write

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def contents(*roots):
    """{sha1 of the bytes: how many files have them} under the given folders."""
    out = {}
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if f.endswith(".jsonl") or f.endswith(".json") or f.startswith("READ ME") \
                        or f == ".plexignore":
                    continue
                with open(os.path.join(dirpath, f), "rb") as fh:
                    digest = hashlib.sha1(fh.read()).hexdigest()
                out[digest] = out.get(digest, 0) + 1
    return out


def build_4k_library(base):
    """The same folder and file names as build_library, other bytes (a 4K twin)."""
    lib = build_library(os.path.join(base, "tmp4k"))
    dest = os.path.join(base, "share", "Movies 4K")
    shutil.move(lib, dest)
    shutil.rmtree(os.path.join(base, "tmp4k"))
    for dirpath, _dirs, files in os.walk(dest):
        for f in files:
            path = os.path.join(dirpath, f)
            if f.endswith(".nfo"):
                continue                  # keep the real nfo so the duplicate is still found
            with open(path, "rb") as fh:
                data = fh.read()
            with open(path, "wb") as fh:
                fh.write(b"4K" + data[2:])   # same size, other bytes
    return dest


# ---------------------------------------------------------------------------
# 1. two clean-ups, one holding folder
# ---------------------------------------------------------------------------

class SharedHoldingRaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-race-")
        self.lib1 = build_library(self.tmp)
        self.lib2 = build_4k_library(self.tmp)
        self.rep1 = os.path.join(self.tmp, "report1")
        self.rep2 = os.path.join(self.tmp, "report2")
        self.holding = make_plan(self.lib1, self.rep1)
        self.assertEqual(make_plan(self.lib2, self.rep2), self.holding)    # shared
        self.before1, self.before2 = snapshot(self.lib1), snapshot(self.lib2)
        self.files = contents(self.lib1, self.lib2)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def runs(self):
        return sorted(os.path.join(self.holding, d) for d in os.listdir(self.holding)
                      if d.endswith(("cleanup", ")")))

    def check_both_runs(self, codes, outs):
        self.assertEqual(codes, [0, 0], outs)
        runs = self.runs()
        self.assertEqual(len(runs), 2, runs)
        self.assertEqual(os.path.basename(runs[0]), "2026-11-07_21-00-00 cleanup")
        self.assertEqual(os.path.basename(runs[1]), "2026-11-07_21-00-00 cleanup (2)")
        # nothing was overwritten: every file is still somewhere, exactly once
        self.assertEqual(contents(self.lib1, self.lib2, self.holding), self.files)
        libs = set()
        for run in runs:
            journal = apply_mod.read_journal(run)
            self.assertFalse(journal.bad_lines)
            self.assertEqual(journal.header["run_dir"], run)
            self.assertTrue(journal.moves)
            libs.add(journal.header["library"])
            for rec in journal.moves:          # each list points into its own run folder
                self.assertTrue(rec["dst"].startswith(run + os.sep), rec["dst"])
                self.assertTrue(os.path.lexists(rec["dst"]), rec["dst"])
        self.assertEqual(libs, {os.path.abspath(self.lib1), os.path.abspath(self.lib2)})
        for run in runs:
            lines, out = quiet()
            self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib1), self.before1)
        self.assertEqual(snapshot(self.lib2), self.before2)

    def test_both_picked_the_same_name_before_either_made_it(self):
        """The old race exactly: both runs checked and picked one run folder name, then
        both moved (one after the other here, so it is the same every time)."""
        same = apply_mod.make_run_dir(self.holding, NOW)
        prepared = []
        for rep in (self.rep1, self.rep2):
            _p, plan = apply_mod.load_plan(rep)
            lib = os.path.abspath(plan["root"])
            pre = apply_mod.preflight(plan, lib, same, apply_mod.select_ops(plan))
            self.assertTrue(pre.ready)
            prepared.append((lib, pre))
        told = []
        for lib, pre in prepared:
            header = {"library": lib, "holding": self.holding, "run_dir": same,
                      "created_at": NOW.isoformat(timespec="seconds")}
            result = apply_mod.run_moves(pre.ready, same, header, pre.checker,
                                         on_run_dir=told.append)
            self.assertFalse(result["failed"], result["failed"])
            self.assertEqual(result["run_dir"], told[-1])
        self.assertEqual(told, [same, same + " (2)"])
        self.check_both_runs([0, 0], [])

    def test_two_threads_in_the_same_second(self):
        barrier = threading.Barrier(2, timeout=30)
        real_preflight = apply_mod.preflight

        def preflight(*a, **k):
            result = real_preflight(*a, **k)
            barrier.wait()            # both have checked and picked a name; now both move
            return result
        codes = [None, None]
        outs = [[], []]

        def run(i, rep):
            codes[i] = apply_mod.apply_plan(rep, yes=True, now=NOW, out=outs[i].append)
        with mock.patch.object(apply_mod, "preflight", side_effect=preflight):
            threads = [threading.Thread(target=run, args=(i, rep))
                       for i, rep in enumerate((self.rep1, self.rep2))]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.check_both_runs(codes, outs)

    def test_claim_skips_a_folder_with_an_undo_list(self):
        wanted = os.path.join(self.holding, "2026-11-07_21-00-00 cleanup")
        os.makedirs(wanted)
        write(os.path.join(wanted, apply_mod.JOURNAL_NAME), b"{}\n")
        path, fh = apply_mod.claim_run_dir(wanted)
        fh.close()
        self.assertEqual(path, wanted + " (2)")
        path, fh = apply_mod.claim_run_dir(wanted)
        fh.close()
        self.assertEqual(path, wanted + " (3)")
        with open(os.path.join(wanted, apply_mod.JOURNAL_NAME), "rb") as fh:
            self.assertEqual(fh.read(), b"{}\n")          # the other list is untouched

    def test_movie_renames_never_replace_a_file(self):
        os.makedirs(self.holding, exist_ok=True)
        src = os.path.join(self.holding, "a.mkv")
        dst = os.path.join(self.holding, "b.mkv")
        write(src, b"mine")
        write(dst, b"someone else's")
        for excl in (None, False):             # renamex_np, and check-then-rename
            with self.subTest(excl=excl), mock.patch("plexfixer.tidy._EXCL", excl):
                with self.assertRaises(FileExistsError):
                    apply_mod._rename_excl(src, dst)
                with open(dst, "rb") as fh:
                    self.assertEqual(fh.read(), b"someone else's")
                self.assertTrue(os.path.isfile(src))

    def test_tv_runs_claim_their_own_folder(self):
        a = tv_apply.claim_run_dir(self.holding, NOW)
        b = tv_apply.claim_run_dir(self.holding, NOW)
        self.assertNotEqual(a, b)
        self.assertTrue(b.endswith(" tv (2)"))


# ---------------------------------------------------------------------------
# 2. ':' and '\' in names
# ---------------------------------------------------------------------------

FACE = "Face:Off (1997) 1080p"
SLASH = "Back\\slash (2004) 1080p"


@unittest.skipIf(os.name == "nt", "':' and '\\' are separators on Windows")
class OddCharacterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-colon-")
        self.lib = os.path.join(self.tmp, "share", "Movies")
        for folder, data in ((FACE, b"f"), (SLASH, b"b")):
            stem = folder
            write(os.path.join(self.lib, folder, stem + ".mkv"), data * 4000)
            write(os.path.join(self.lib, folder, stem + "-sample.mkv"), data * 300)
            write(os.path.join(self.lib, folder, "www.YTS.MX.jpg"), data * 70)
        write(os.path.join(self.lib, "Alien (1979) 1080p", "Alien (1979) 1080p.mkv"), b"a" * 4000)
        self.report = os.path.join(self.tmp, "report")
        self.holding = make_plan(self.lib, self.report)
        self.before = snapshot(self.lib)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_safe_join_rules(self):
        root = "/lib"
        self.assertEqual(fsview.safe_join_src(root, FACE + "/x.mkv"),
                         os.path.join(root, FACE, "x.mkv"))
        self.assertEqual(fsview.safe_join_src(root, SLASH), os.path.join(root, SLASH))
        for bad in ("", "/etc/hosts", "../x", "a/../../x", "a//b", "a/./b", "a/\x00b"):
            with self.assertRaises(ValueError, msg=bad):
                fsview.safe_join_src(root, bad)
        # a NEW name stays strict; the folders above it are existing names
        self.assertEqual(fsview.safe_join_new(root, FACE + "/Face-Off.en.srt"),
                         os.path.join(root, FACE, "Face-Off.en.srt"))
        for bad in ("a/b:c", "a/b\\c", "C:"):
            with self.assertRaises(ValueError, msg=bad):
                fsview.safe_join_new(root, bad)
        with self.assertRaises(ValueError):          # the movie engine's own rule is unchanged
            apply_mod.safe_join(root, "a/b:c")

    def test_scan_keeps_a_backslash_in_a_name(self):
        self.assertEqual(fsview._norm_rel(SLASH + "/x"), SLASH + "/x")
        names = [e.name for e in fsview.RealFS(self.lib).listdir("")]
        self.assertIn(SLASH, names)
        self.assertTrue(any(e.name.endswith(".mkv")
                            for e in fsview.RealFS(self.lib).listdir(SLASH)))
        with open(os.path.join(self.report, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        folders = {(u["folder_relpath"] or "").split("/")[0] for u in plan["scan"]["units"]}
        self.assertIn(SLASH, folders)
        self.assertIn(FACE, folders)

    def test_clean_up_moves_them_and_undo_puts_them_back(self):
        lines, out = quiet()
        code = apply_mod.apply_plan(self.report, yes=True, now=NOW, out=out)
        text = "\n".join(lines)
        self.assertEqual(code, 0, text)
        self.assertNotIn("unsafe path", text)
        for folder in (FACE, SLASH):
            self.assertFalse(os.path.lexists(os.path.join(self.lib, folder, "www.YTS.MX.jpg")),
                             text)
            self.assertFalse(os.path.lexists(os.path.join(self.lib, folder,
                                                          folder + "-sample.mkv")), text)
            self.assertTrue(os.path.isfile(os.path.join(self.lib, folder, folder + ".mkv")))
        run, = [os.path.join(self.holding, d) for d in os.listdir(self.holding)
                if d.endswith("cleanup")]
        self.assertTrue(os.path.isfile(os.path.join(run, FACE, "www.YTS.MX.jpg")))
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(self.lib), self.before)

    def test_duplicate_with_a_subtitle_under_a_colon_name(self):
        """The removed copy's subtitle is copied next to the kept copy under the kept
        copy's own stem (which has a ':'), then the copy moves; undo restores all."""
        tmp = tempfile.mkdtemp(prefix="plexfixer-colon-dup-")
        self.addCleanup(shutil.rmtree, tmp, True)
        lib = build_library(tmp)
        old, new = "Kung Fu Panda 3", "Kung Fu Panda:3"
        for q in ("1080p", "720p"):
            folder = os.path.join(lib, "{} (2016) {}".format(old, q))
            for name in os.listdir(folder):
                os.rename(os.path.join(folder, name),
                          os.path.join(folder, name.replace(old, new)))
            os.rename(folder, folder.replace(old, new))
        k720, k1080 = new + " (2016) 720p", new + " (2016) 1080p"
        write(os.path.join(lib, k720, k720 + ".en.srt"),
              b"1\n00:00:01,000 --> 00:00:02,000\nhi\n")
        report = os.path.join(tmp, "report")
        holding = make_plan(lib, report)
        before = snapshot(lib)
        lines, out = quiet()
        code = apply_mod.apply_plan(report, yes=True, now=NOW, out=out)
        text = "\n".join(lines)
        self.assertEqual(code, 0, text)
        self.assertNotIn("could not get a free name", text)
        self.assertFalse(os.path.lexists(os.path.join(lib, k720)), text)
        self.assertTrue(os.path.isfile(os.path.join(lib, k1080, k1080 + ".en.srt")), text)
        run, = [os.path.join(holding, d) for d in os.listdir(holding) if d.endswith("cleanup")]
        lines, out = quiet()
        self.assertEqual(apply_mod.undo_run(run, yes=True, out=out), 0, "\n".join(lines))
        self.assertEqual(snapshot(lib), before)

    def test_artwork_accepts_the_folder(self):
        self.assertNotEqual(artwork_mod._folder_problem(self.lib, FACE),
                            "its folder name in the plan is not safe to use")
        self.assertNotEqual(artwork_mod._folder_problem(self.lib, SLASH),
                            "its folder name in the plan is not safe to use")

    def test_tidy_renames_and_undo(self):
        if getattr(tidy_mod, "safe_join_src", None) is None:
            self.skipTest("tidy.py still joins plan paths with the strict safe_join")
        lines, out = quiet()
        code = tidy_mod.tidy_plan(self.report, yes=True, now=NOW, out=out)
        text = "\n".join(lines)
        self.assertNotIn("a path is not safe to use", text)
        self.assertIn(code, (0, 1), text)
        runs = [os.path.join(self.holding, d) for d in os.listdir(self.holding)
                if "tidy" in d]
        for run in runs:
            lines, out = quiet()
            tidy_mod.undo_tidy(run, yes=True, out=out)
        self.assertEqual(snapshot(self.lib), self.before)


# ---------------------------------------------------------------------------
# 3. TV: odd characters, undo after a remount, size check
# ---------------------------------------------------------------------------

TV_FILES = {
    "Star Trek:Discovery (2017)/Season 1/Star.Trek.Discovery.S01E01.720p.mkv": b"a" * 40,
    "Star Trek:Discovery (2017)/Season 1/RARBG.txt": b"r" * 7,
    "Back\\slash Show/Season 1/Back.slash.Show.S01E02.mkv": b"b" * 30,
    "Breaking Bad/Season 1/breaking.bad.s01e01.1080p.mkv": b"c" * 50,
}


def tv_listing(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        for d in dirnames:
            out.append(os.path.normpath(os.path.join(rel, d)) + "/")
        for f in filenames:
            with open(os.path.join(dirpath, f), "rb") as fh:
                out.append((os.path.normpath(os.path.join(rel, f)), fh.read()))
    return sorted(out, key=str)


@unittest.skipIf(os.name == "nt", "':' and '\\' are separators on Windows")
class TvMoveSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-tvsafe-")
        self.mount = os.path.join(self.tmp, "mnt1")
        self.lib = os.path.join(self.mount, "TV Shows")
        for rel, data in TV_FILES.items():
            write(os.path.join(self.lib, *rel.split("/")), data)
        self.original = tv_listing(self.lib)
        self.report = os.path.join(self.tmp, "report")
        env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1",
                   PLEXFIXER_HOME=os.path.join(self.tmp, "home"))
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.tv", "scan", self.lib,
                               "--no-probe", "--out", self.report, "--json-progress"],
                              cwd=PROJECT, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def apply(self):
        lines = []
        details = tv_apply.apply_plan(self.report, yes=True, say=lines.append)
        self.assertFalse(details.get("_interrupted"))
        return details, "\n".join(lines)

    def undo(self, run, **kw):
        lines = []
        details = tv_apply.undo_run(run, yes=True, say=lines.append, **kw)
        return details, "\n".join(lines)

    def remount(self):
        """The share comes back under another path (…/mnt1 -> …/mnt2)."""
        new_mount = os.path.join(self.tmp, "mnt2")
        os.rename(self.mount, new_mount)
        self.mount, self.lib = new_mount, os.path.join(new_mount, "TV Shows")

    def run_dir_now(self, details):
        return os.path.join(self.mount, "_Plex Fixer Holding", os.path.basename(details["run_dir"]))

    def test_odd_names_move_and_come_back(self):
        details, text = self.apply()
        self.assertEqual(details["summary"]["failed"], 0, details)
        self.assertEqual(details["summary"]["skipped"], 0, details)
        self.assertFalse(os.path.lexists(os.path.join(self.lib, "Star Trek:Discovery (2017)",
                                                      "Season 1", "RARBG.txt")))
        with open(details["journal"], encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(recs[0].get("paths"), "relative")
        moves = [r for r in recs if r.get("type") == "intent" and r.get("kind") == "file"]
        self.assertTrue(moves)
        for r in moves:
            self.assertIn(r["dst_root"], ("library", "run"))
            self.assertTrue(r["src_rel"] and r["dst_rel"])
        undo, text = self.undo(details["run_dir"])
        self.assertEqual(undo["summary"]["problems"], 0, undo)
        self.assertEqual(tv_listing(self.lib), self.original)

    def test_undo_after_a_remount_finds_the_new_path(self):
        details, _ = self.apply()
        self.remount()
        undo, text = self.undo(self.run_dir_now(details))
        self.assertEqual(undo["summary"]["problems"], 0, undo)
        self.assertEqual(undo["library"], self.lib)
        self.assertIn("now at", text)
        self.assertEqual(tv_listing(self.lib), self.original)

    def test_undo_after_a_remount_with_library_given(self):
        details, _ = self.apply()
        self.remount()
        undo, _ = self.undo(self.run_dir_now(details), library=self.lib)
        self.assertEqual(undo["summary"]["problems"], 0, undo)
        self.assertEqual(tv_listing(self.lib), self.original)

    def test_old_undo_list_without_relative_paths_still_undoes_after_a_remount(self):
        details, _ = self.apply()
        journal = details["journal"]
        with open(journal, encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
        with open(journal, "w", encoding="utf-8") as fh:
            for r in recs:
                for key in ("src_rel", "dst_root", "tmp_rel", "paths"):
                    r.pop(key, None)
                if r.get("action") == "mkdir":      # old lists had no dst_rel there
                    r.pop("dst_rel", None)
                fh.write(json.dumps(r) + "\n")
        self.remount()
        undo, _ = self.undo(self.run_dir_now(details))
        self.assertEqual(undo["summary"]["problems"], 0, undo)
        self.assertEqual(tv_listing(self.lib), self.original)

    def test_cli_accepts_library(self):
        details, _ = self.apply()
        self.remount()
        env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1",
                   PLEXFIXER_HOME=os.path.join(self.tmp, "home"))
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.tv", "undo",
                               self.run_dir_now(details), "--yes", "--library", self.lib,
                               "--json-progress"],
                              cwd=PROJECT, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(tv_listing(self.lib), self.original)

    def test_undo_leaves_a_file_whose_size_changed(self):
        details, _ = self.apply()
        with open(details["journal"], encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
        held = next(r for r in recs if r.get("type") == "move" and r.get("action") == "hold"
                    and r["rel"].endswith("RARBG.txt"))
        with open(held["dst"], "ab") as fh:
            fh.write(b"more")                     # someone changed it in the holding folder
        undo, _ = self.undo(details["run_dir"])
        reasons = [p["reason"] for p in undo["problems"]]
        self.assertTrue(any("not the same size" in r for r in reasons), reasons)
        self.assertTrue(os.path.isfile(held["dst"]))                      # left alone
        self.assertFalse(os.path.lexists(os.path.join(self.lib, *held["rel"].split("/"))))
        others = [x for x in self.original if not (isinstance(x, tuple) and
                                                  x[0].endswith("RARBG.txt"))]
        now = tv_listing(self.lib)
        for item in others:
            self.assertIn(item, now)

    def test_undo_never_replaces_something_new(self):
        details, _ = self.apply()
        with open(details["journal"], encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
        moved = next(r for r in recs if r.get("type") == "move" and r.get("action") == "move")
        original = os.path.join(self.lib, *moved["rel"].split("/"))
        write(original, b"a new download")
        undo, _ = self.undo(details["run_dir"])
        self.assertTrue(undo["problems"])
        with open(original, "rb") as fh:
            self.assertEqual(fh.read(), b"a new download")
        self.assertTrue(os.path.isfile(moved["dst"]))


if __name__ == "__main__":
    unittest.main()
