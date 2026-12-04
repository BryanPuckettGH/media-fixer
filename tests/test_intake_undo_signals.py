"""Intake: undo of copies whose last step line is missing, undo's exit code, and
SIGTERM as Stop with --json-progress.

    python3 -B -m unittest tests.test_intake_undo_signals
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import tempfile
import time
from unittest import mock

from plexfixer import intake
from tests.test_intake import INCEPTION, MATRIX, IntakeCase, listing, make


def _events(out):
    return [json.loads(line) for line in out.splitlines() if line.strip()]


class _CopyCase(IntakeCase):
    """The downloads folder is on another drive (st_dev differs; simulated)."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="plexfixer-intake-undo-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.drive_a = os.path.join(self.base, "DriveA")       # downloads
        self.drive_b = os.path.join(self.base, "DriveB")       # movies
        self.inbox = os.path.join(self.drive_a, "Downloads")
        self.library = os.path.join(self.drive_b, "Movies")
        self.out = os.path.join(self.base, "report")
        os.makedirs(self.inbox)
        os.makedirs(self.library)
        real_a = os.path.realpath(self.drive_a)

        def fake_device(path):
            os.stat(path)
            real = os.path.realpath(path)
            return 7001 if (real == real_a or real.startswith(real_a + os.sep)) else 7002

        patcher = mock.patch.object(intake, "_device", side_effect=fake_device)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_dirs(self):
        holding = os.path.join(self.drive_b, "_Plex Fixer Holding")
        if not os.path.isdir(holding):
            return []
        return sorted(os.path.join(holding, d) for d in os.listdir(holding)
                      if d.endswith(" intake"))

    def journal_path(self, run_dir):
        return os.path.join(run_dir, intake.JOURNAL_NAME)

    def drop_lines(self, run_dir, keep):
        """Rewrite the undo list without the lines keep(record) refuses."""
        path = self.journal_path(run_dir)
        with open(path, encoding="utf-8") as fh:
            lines = [json.loads(line) for line in fh.read().splitlines()]
        with open(path, "w", encoding="utf-8") as fh:
            for rec in lines:
                if keep(rec):
                    fh.write(json.dumps(rec) + "\n")

    def undo(self, run_dir):
        code, out, err = self.run_cli("undo", run_dir, "--yes", "--json-progress")
        return code, _events(out)[-1], err


class UndoCopyChecksTheDiskTest(_CopyCase):
    """Bug 2: the 'held' (or 'placed') step line is missing from the undo list."""

    def _apply_one(self):
        self.down(INCEPTION)
        self.scan()
        before = listing(self.inbox), listing(self.library)
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertNotIn(INCEPTION, listing(self.inbox))
        return self.run_dirs()[0], before

    def test_original_in_the_holding_folder_comes_back_without_a_held_line(self):
        run_dir, (inbox_before, library_before) = self._apply_one()
        # The run ended right after the original went to the holding folder.
        self.drop_lines(run_dir, lambda r: r.get("step") != "held" and r.get("type") != "done")
        code, done, err = self.undo(run_dir)
        self.assertEqual(code, 0, err)
        self.assertEqual(done["summary"]["problems"], 0)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)
        self.assertEqual(self.undo(run_dir)[1]["summary"]["steps"], 0)

    def test_placed_copy_is_put_aside_without_placed_or_held_lines(self):
        run_dir, (inbox_before, library_before) = self._apply_one()
        self.drop_lines(run_dir, lambda r: r.get("step") not in ("placed", "held")
                        and r.get("type") != "done")
        code, done, err = self.undo(run_dir)
        self.assertEqual(code, 0, err)
        self.assertEqual(done["summary"]["problems"], 0)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)
        parked = []
        for _dirpath, _dirs, files in os.walk(os.path.join(run_dir, intake.PARKED_DIR)):
            parked.extend(files)
        self.assertEqual(parked, ["Inception (2010) [720p].mkv"])

    def test_a_different_file_at_the_new_name_is_never_put_aside(self):
        run_dir, _before = self._apply_one()
        self.drop_lines(run_dir, lambda r: r.get("step") not in ("placed", "held")
                        and r.get("type") != "done")
        movie = os.path.join(self.library, "Inception (2010) [720p]",
                             "Inception (2010) [720p].mkv")
        size = os.path.getsize(movie)
        os.remove(movie)
        make(movie, data=b"x" * 10)
        os.truncate(movie, size)            # same size, other content
        code, done, err = self.undo(run_dir)
        # The original comes back; the other file and its folder stay (a problem: exit 1).
        self.assertEqual(code, intake.EXIT_ERROR, err)
        self.assertEqual(done["summary"]["problems"], 1)
        self.assertTrue(os.path.isfile(movie))
        with open(movie, "rb") as fh:
            self.assertEqual(fh.read(10), b"x" * 10)
        self.assertIn(INCEPTION, listing(self.inbox))


class BrokenUndoListDuringACopyTest(_CopyCase):
    """Bug 2: the undo list cannot be written in the middle of a copy."""

    def _apply_with_broken_journal_at(self, step):
        self.add_matrix()
        self.down(INCEPTION)
        self.scan()
        inbox_before, library_before = listing(self.inbox), listing(self.library)
        real_write = intake._Journal._write
        broken = [False]

        def write(journal, record):
            if broken[0] or record.get("step") == step:
                broken[0] = True
                raise intake.IntakeError("The undo list could not be written (disk full).",
                                         intake.EXIT_ERROR)
            return real_write(journal, record)

        with mock.patch.object(intake._Journal, "_write", write):
            code, out, err = self.apply("--json-progress")
        self.assertTrue(broken[0])
        self.assertEqual(code, intake.EXIT_ERROR, err)
        self.assertEqual(_events(out)[-1]["event"], "error")
        return inbox_before, library_before

    def _check_put_back(self, inbox_before, library_before):
        # The file being copied is back (and nothing is stranded in the holding folder);
        # what was added before the failure is on the list, so undo puts it back.
        held = os.path.join(self.drive_a, "_Plex Fixer Holding")
        run_dir = self.run_dirs()[0]
        code, done, err = self.undo(run_dir)
        self.assertEqual(code, 0, err)
        self.assertEqual(done["summary"]["problems"], 0)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)
        originals = []
        for _dirpath, _dirs, files in os.walk(held):
            originals.extend(f for f in files if f != intake.HOLDING_README)
        self.assertEqual(originals, [])
        code, done, _err = self.undo(run_dir)
        self.assertEqual((code, done["summary"]["problems"]), (0, 0))
        self.assertEqual(listing(self.inbox), inbox_before)

    def test_held_line_fails(self):
        before = self._apply_with_broken_journal_at("held")
        # Right after the failure, the first file is already back where it was.
        first = sorted(listing(self.inbox))
        self.assertTrue(any(k.endswith(".mkv") for k in first))
        self._check_put_back(*before)

    def test_placed_line_fails(self):
        self._check_put_back(*self._apply_with_broken_journal_at("placed"))

    def test_the_put_back_happens_in_the_same_run(self):
        self.down(INCEPTION)
        self.scan()
        inbox_before, library_before = listing(self.inbox), listing(self.library)
        real_write = intake._Journal._write
        broken = [False]

        def write(journal, record):
            if broken[0] or record.get("step") == "held":
                broken[0] = True
                raise intake.IntakeError("The undo list could not be written.", intake.EXIT_ERROR)
            return real_write(journal, record)

        with mock.patch.object(intake._Journal, "_write", write):
            code, _out, err = self.apply()
        self.assertEqual(code, intake.EXIT_ERROR, err)
        # The file is back at once; only the new (empty) movie folder is left for undo.
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), {"Inception (2010) [720p]/": None})
        code, done, err = self.undo(self.run_dirs()[0])
        self.assertEqual((code, done["summary"]["problems"]), (0, 0), err)
        self.assertEqual(listing(self.library), library_before)


class UndoExitCodeTest(IntakeCase):
    """Bug 3: an undo that could not put everything back exits 1."""

    def test_problems_make_exit_1(self):
        self.down(INCEPTION)
        self.scan()
        code, out, err = self.apply("--json-progress")
        self.assertEqual(code, 0, err)
        run_dir = _events(out)[-1]["run_dir"]
        movie = os.path.join(self.library, "Inception (2010) [720p]",
                             "Inception (2010) [720p].mkv")
        with open(movie, "ab") as fh:
            fh.write(b"changed after it was added")
        code, out, err = self.run_cli("undo", run_dir, "--yes", "--json-progress")
        self.assertEqual(code, intake.EXIT_ERROR, err)
        done = _events(out)[-1]
        self.assertEqual((done["event"], done["exit"]), ("done", intake.EXIT_ERROR))
        self.assertGreaterEqual(done["summary"]["problems"], 1)
        self.assertTrue(os.path.isfile(movie))

    def test_clean_undo_is_exit_0(self):
        self.down(INCEPTION)
        self.scan()
        code, out, err = self.apply("--json-progress")
        self.assertEqual(code, 0, err)
        code, out, err = self.run_cli("undo", _events(out)[-1]["run_dir"], "--yes",
                                      "--json-progress")
        self.assertEqual(code, 0, err)
        self.assertEqual(_events(out)[-1]["exit"], 0)


def _send_sigterm():
    os.kill(os.getpid(), signal.SIGTERM)
    for _ in range(100):            # the handler runs at the next bytecode; never wait long
        time.sleep(0.01)


class SigtermIsStopTest(IntakeCase):
    """Bug 24: with --json-progress, SIGTERM stops like Ctrl-C and ends with one event."""

    def setUp(self):
        super().setUp()
        # A guard handler, so a SIGTERM that the engine does not catch fails the test
        # instead of ending the test run.
        self.stray = []
        self.guard = lambda signum, frame: self.stray.append(signum)
        old = signal.signal(signal.SIGTERM, self.guard)
        self.addCleanup(signal.signal, signal.SIGTERM, old)

    def test_scan_stops_with_exit_130_and_kills_ffprobe(self):
        self.down(INCEPTION)

        def scan(*_args, **_kw):
            _send_sigterm()
            raise AssertionError("SIGTERM did not stop the scan")

        with mock.patch.object(intake, "scan_intake", side_effect=scan), \
                mock.patch.object(intake, "_kill_running_probes") as killer:
            code, out, err = self.run_cli("scan", self.inbox, "--library", self.library,
                                          "--out", self.out, "--no-probe", "--json-progress")
        self.assertEqual(code, intake.EXIT_INTERRUPTED, err)
        events = _events(out)
        ends = [e for e in events if e["event"] in ("done", "error")]
        self.assertEqual(len(ends), 1)
        self.assertEqual((ends[0]["event"], ends[0]["exit"]), ("error", intake.EXIT_INTERRUPTED))
        self.assertTrue(ends[0]["message"].startswith("Stopped"))
        self.assertGreaterEqual(killer.call_count, 1)
        self.assertEqual(self.stray, [])
        self.assertIs(signal.getsignal(signal.SIGTERM), self.guard)   # put back
        self.assertFalse(os.path.exists(os.path.join(self.out, intake.PLAN_NAME)))

    def test_apply_stops_between_two_movies(self):
        self.add_matrix()
        self.down(INCEPTION)
        self.scan()
        real_precheck = intake._precheck
        calls = [0]

        def precheck(*args, **kw):
            calls[0] += 1
            if calls[0] == 1:
                _send_sigterm()
            return real_precheck(*args, **kw)

        with mock.patch.object(intake, "_precheck", side_effect=precheck):
            code, out, err = self.apply("--json-progress")
        self.assertEqual(code, intake.EXIT_INTERRUPTED, err)
        done = _events(out)[-1]
        self.assertEqual((done["event"], done["exit"]), ("done", intake.EXIT_INTERRUPTED))
        self.assertEqual(done["summary"]["added"], 1)        # the movie it was on finished
        self.assertTrue(done["summary"]["interrupted"])
        self.assertEqual(self.stray, [])
        self.assertIs(signal.getsignal(signal.SIGTERM), self.guard)

    def test_without_json_progress_sigterm_is_left_alone(self):
        seen = []

        def scan(*_args, **_kw):
            seen.append(signal.getsignal(signal.SIGTERM))
            return {}

        with mock.patch.object(intake, "scan_intake", side_effect=scan), \
                mock.patch.object(intake, "write_plan", side_effect=intake.IntakeError("x")):
            self.run_cli("scan", self.inbox, "--library", self.library, "--out", self.out,
                         "--no-probe")
        self.assertEqual(seen, [self.guard])


class KillRunningProbesTest(IntakeCase):
    def test_calls_the_probe_helper(self):
        calls = []
        with mock.patch.object(intake.probe_mod, "stop_running_probes",
                               lambda: calls.append(1), create=True):
            intake._kill_running_probes()
        self.assertEqual(calls, [1])

    def test_a_failing_helper_never_raises(self):
        def boom():
            raise RuntimeError("boom")

        with mock.patch.object(intake.probe_mod, "stop_running_probes", boom, create=True):
            intake._kill_running_probes()


if __name__ == "__main__":  # pragma: no cover
    import unittest
    unittest.main()
