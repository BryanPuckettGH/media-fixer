"""History for every kind of run: clean-up, tidy-up, TV, artwork, TV split, intake and
info files (nfo). Fake run folders are built in a temporary holding folder (only the
undo list matters to `history`), then collect_runs and the printed / --json history
are checked."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import unittest.mock

from plexfixer import cli
from tests.test_cli import run_main

HOLDING = "_Plex Fixer Holding"


def _write_jsonl(path, records, torn_tail=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")
        if torn_tail:
            fh.write('{"type": "und')            # a line cut short by a crash


class HistoryKindsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-history-kinds-")
        self.lib = os.path.join(self.tmp, "Movies")
        self.other = os.path.join(self.tmp, "Other Movies")
        self.tv = os.path.join(self.tmp, "TV Shows")
        for d in (self.lib, self.other, self.tv):
            os.makedirs(d)
        self.holding = os.path.join(self.tmp, HOLDING)
        os.makedirs(self.holding)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- fake run folders ------------------------------------------------------------

    def run_dir(self, stamp, kind):
        path = os.path.join(self.holding, "{} {}".format(stamp, kind))
        os.makedirs(path)
        return path

    def make_cleanup(self, stamp="2026-11-01_10-00-00", library=None):
        d = self.run_dir(stamp, "cleanup")
        _write_jsonl(os.path.join(d, "plex-fixer-undo.jsonl"), [
            {"type": "header", "version": 1, "library": library or self.lib,
             "created_at": "2026-11-01T10:00:00", "plan": "/r/plan.json"},
            {"type": "move", "i": 1, "src": "a", "dst": "b", "size": 1000},
            {"type": "move", "i": 2, "src": "c", "dst": "d", "size": 500},
        ])
        return d

    def make_split(self, stamp="2026-11-05_09-00-00", root=None, undone=(), torn=False):
        d = self.run_dir(stamp, "split")
        root = root or self.lib
        recs = [{"type": "header", "version": 1, "kind": "split", "root": root,
                 "tv_dest": self.tv, "report_dir": "/r", "plan": "/r/split-plan.json",
                 "run_dir": d, "created_at": stamp[:10] + "T" + stamp[11:].replace("-", ":")},
                {"type": "mkdir", "path": self.tv}]
        moves = [(1, "show-a", 4000), (2, "show-a", 6000), (3, "show-b", 2500), (4, "show-c", 9)]
        for i, item, size in moves:
            rec = {"i": i, "item": item, "src": os.path.join(root, "x%d" % i),
                   "dst": os.path.join(self.tv, "x%d" % i), "is_dir": False, "size": size,
                   "kind": "folder", "show": item}
            recs.append(dict(rec, type="intent"))
            if i == 4:
                recs.append({"type": "abandoned", "i": 4, "reason": "busy"})
            else:
                recs.append(dict(rec, type="move"))
        for i in undone:
            recs.append({"type": "undo-intent", "i": i})
            recs.append({"type": "undone", "i": i})
        _write_jsonl(os.path.join(d, "plex-fixer-split-undo.jsonl"), recs, torn_tail=torn)
        return d

    def make_intake(self, stamp="2026-11-06_09-00-00", library=None, undone=()):
        d = self.run_dir(stamp, "intake")
        recs = [{"type": "header", "version": 1, "kind": "intake",
                 "inbox": os.path.join(self.tmp, "Downloads"), "library": library or self.lib,
                 "plan": "/r/intake-plan.json", "run_dir": d,
                 "created_at": "2026-11-06T09:00:00"}]
        n = 0

        def step(action, **fields):
            nonlocal n
            n += 1
            recs.append(dict(fields, type="intent", i=n, action=action))
            return n

        i = step("mkdir", dst="The Matrix (1999)")
        recs.append({"type": "done", "i": i})
        for name, size in (("The Matrix (1999).mkv", 7000), ("The Matrix (1999).en.srt", 30)):
            i = step("move", src="dl/" + name, dst="The Matrix (1999)/" + name, size=size,
                     mtime=1.0, item="m1")
            recs.append({"type": "done", "i": i})
        i = step("move", src="dl/Heat.mkv", dst="Heat (1995)/Heat (1995).mkv", size=5000,
                 mtime=1.0, item="m2")
        recs.append({"type": "done", "i": i})
        i = step("move", src="dl/Ran.mkv", dst="Ran (1985)/Ran (1985).mkv", size=999,
                 mtime=1.0, item="m3")
        recs.append({"type": "abandoned", "i": i})
        i = step("rmdir", src="dl")
        recs.append({"type": "done", "i": i})
        for j in undone:
            recs.append({"type": "undone", "i": j})
        _write_jsonl(os.path.join(d, "plex-fixer-intake-undo.jsonl"), recs)
        return d

    def make_files_run(self, kind, journal, stamp, library=None, undone=()):
        d = self.run_dir(stamp, kind)
        recs = [{"type": "header", "version": 1, "kind": kind, "library": library or self.lib,
                 "created_at": stamp[:10] + "T12:00:00"}]
        for i, size in ((1, 120), (2, 80), (3, 55)):
            rec = {"i": i, "path": os.path.join(self.lib, "M%d" % i, "movie.nfo"),
                   "size": size, "sha256": "%064x" % i}
            recs.append(dict(rec, type="intent"))
            if i == 3:
                recs.append({"type": "abandoned", "i": 3})
            else:
                recs.append(dict(rec, type="created"))
        for i in undone:
            recs.append({"type": "undone", "i": i})
        _write_jsonl(os.path.join(d, journal), recs)
        return d

    # ---- the tests -------------------------------------------------------------------

    def test_every_kind_is_found_and_described(self):
        self.make_cleanup()
        split = self.make_split()
        intake = self.make_intake()
        nfo = self.make_files_run("nfo", "plex-fixer-nfo-undo.jsonl", "2026-11-07_09-00-00")
        art = self.make_files_run("artwork", "plex-fixer-artwork-undo.jsonl",
                                  "2026-11-03_09-00-00")
        runs = cli.collect_runs(self.holding, self.lib)
        kinds = [r["kind"] for r in runs]
        self.assertEqual(kinds, ["nfo", "intake", "split", "artwork", "cleanup"])
        by = {r["kind"]: r for r in runs}
        for r in runs:
            for key in ("created_at", "library", "items", "bytes", "undone"):
                self.assertIn(key, r, (r["kind"], key))
            self.assertNotIn("problem", r)

        s = by["split"]
        self.assertEqual(s["run_dir"], split)
        self.assertEqual(s["items"], 3)               # the abandoned move is left out
        self.assertEqual(s["shows"], 2)
        self.assertEqual(s["bytes"], 12500)
        self.assertEqual(s["library"], self.lib)
        self.assertEqual(s["tv_dest"], self.tv)
        self.assertEqual(s["created_at"], "2026-11-05T09:00:00")
        self.assertFalse(s["undone"])

        i = by["intake"]
        self.assertEqual(i["run_dir"], intake)
        self.assertEqual(i["items"], 3)               # file moves only, not mkdir / rmdir
        self.assertEqual(i["movies"], 2)
        self.assertEqual(i["bytes"], 12030)
        self.assertFalse(i["undone"])

        n = by["nfo"]
        self.assertEqual(n["run_dir"], nfo)
        self.assertEqual((n["items"], n["files"], n["bytes"]), (2, 2, 200))
        self.assertEqual(by["artwork"]["run_dir"], art)
        self.assertEqual(by["artwork"]["items"], 2)
        self.assertEqual(by["cleanup"]["library"], self.lib)

    def test_undone_and_partly_undone(self):
        self.make_split("2026-11-05_09-00-00", undone=(1, 2, 3))
        self.make_intake("2026-11-06_09-00-00", undone=(2,))
        self.make_files_run("nfo", "plex-fixer-nfo-undo.jsonl", "2026-11-07_09-00-00",
                            undone=(1, 2))
        by = {r["kind"]: r for r in cli.collect_runs(self.holding, self.lib)}
        self.assertTrue(by["split"]["undone"])
        self.assertEqual(by["split"]["undone_items"], 3)
        self.assertFalse(by["intake"]["undone"])
        self.assertEqual(by["intake"]["undone_items"], 1)
        self.assertTrue(by["nfo"]["undone"])

    def test_runs_of_other_folders_are_left_out(self):
        self.make_split("2026-11-05_09-00-00")
        self.make_split("2026-11-05_10-00-00", root=self.other)
        self.make_intake("2026-11-06_09-00-00", library=self.other)
        self.make_files_run("nfo", "plex-fixer-nfo-undo.jsonl", "2026-11-07_09-00-00",
                            library=self.other)
        mine = cli.collect_runs(self.holding, self.lib)
        self.assertEqual([(r["kind"], r["name"]) for r in mine],
                         [("split", "2026-11-05_09-00-00 split")])
        theirs = cli.collect_runs(self.holding, self.other)
        self.assertEqual(sorted(r["kind"] for r in theirs), ["intake", "nfo", "split"])
        self.assertEqual(len(cli.collect_runs(self.holding)), 4)

    def test_split_moves_rolled_back_during_the_run_do_not_count(self):
        d = self.make_split()
        with open(os.path.join(d, "plex-fixer-split-undo.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "undo-intent", "i": 3, "note": "rollback"}) + "\n")
            fh.write(json.dumps({"type": "undone", "i": 3, "note": "put back at once"}) + "\n")
        (run,) = cli.collect_runs(self.holding, self.lib)
        self.assertEqual((run["items"], run["shows"], run["bytes"]), (2, 1, 10000))
        self.assertEqual(run["undone_items"], 0)
        self.assertFalse(run["undone"])

    def test_a_torn_last_line_is_ignored(self):
        self.make_split(torn=True)
        (run,) = cli.collect_runs(self.holding, self.lib)
        self.assertNotIn("problem", run)
        self.assertEqual(run["items"], 3)

    def test_a_damaged_split_list_is_shown_with_a_problem(self):
        d = self.run_dir("2026-11-05_09-00-00", "split")
        _write_jsonl(os.path.join(d, "plex-fixer-split-undo.jsonl"),
                     [{"type": "header", "kind": "not-split"}])
        (run,) = cli.collect_runs(self.holding, self.lib)
        self.assertEqual(run["kind"], "split")
        self.assertIn("problem", run)
        self.assertEqual(run["created_at"], "2026-11-05T09:00:00")   # from the folder name

    def test_history_command_prints_and_lists_them(self):
        self.make_cleanup()
        self.make_split()
        self.make_intake(undone=(2,))
        self.make_files_run("nfo", "plex-fixer-nfo-undo.jsonl", "2026-11-07_09-00-00",
                            undone=(1, 2))
        with unittest.mock.patch.dict(os.environ, {"PLEXFIXER_CONFIG_DIR": self.tmp}):
            code, out, _err = run_main(["history", self.lib])
            self.assertEqual(code, 0)
            lines = [l for l in out.splitlines() if l.startswith("  2026")]
            self.assertEqual(len(lines), 4)
            self.assertIn("info files", lines[0])
            self.assertIn("put back", lines[0])
            self.assertIn("intake", lines[1])
            self.assertIn("partly put back", lines[1])
            self.assertIn("TV split", lines[2])
            self.assertIn("3 items", lines[2])
            self.assertIn("not undone", lines[2])
            self.assertIn("clean-up", lines[3])

            code, out, _err = run_main(["history", self.lib, "--json"])
            self.assertEqual(code, 0)
            runs = json.loads(out)
            self.assertEqual([r["kind"] for r in runs], ["nfo", "intake", "split", "cleanup"])

    def test_empty_holding_folder_message(self):
        with unittest.mock.patch.dict(os.environ, {"PLEXFIXER_CONFIG_DIR": self.tmp}):
            code, out, _err = run_main(["history", self.lib])
        self.assertEqual(code, 0)
        self.assertIn("No earlier runs", out)


if __name__ == "__main__":
    unittest.main()
