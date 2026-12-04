"""Regression tests: `plexfixer undo` of every run kind `history` lists, runs that
changed nothing, the "undo the later runs first" hint, and Stop / SIGTERM during a
scan leaving no ffprobe behind."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

from plexfixer import apply as apply_mod
from plexfixer import cli
from plexfixer import probe as probe_mod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSIX = os.name == "posix"


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def write_journal(folder, name, records):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")
    return path


# ---------------------------------------------------------------------------
# Bug 5: `plexfixer undo` of artwork / split / intake / nfo (and TV) runs
# ---------------------------------------------------------------------------

class UndoOtherKindsTests(unittest.TestCase):
    KINDS = (("artwork", "plex-fixer-artwork-undo.jsonl", "plexfixer.artwork"),
             ("split", "plex-fixer-split-undo.jsonl", "plexfixer.split"),
             ("intake", "plex-fixer-intake-undo.jsonl", "plexfixer.intake"),
             ("nfo", "plex-fixer-nfo-undo.jsonl", "plexfixer.nfo_write"),
             ("tv", cli.TV_JOURNAL_NAME, "plexfixer.tv.cli"))

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-undo-kinds-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def make_run(self, kind, journal):
        folder = os.path.join(self.tmp, "2026-11-05_09-00-00 " + kind)
        write_journal(folder, journal, [{"type": "header", "kind": kind}])
        return folder

    def test_plain_undo_hands_off_to_the_module_that_made_the_run(self):
        import importlib
        for kind, journal, module in self.KINDS:
            with self.subTest(kind=kind):
                folder = self.make_run(kind, journal)
                target = importlib.import_module(module)
                with mock.patch.object(target, "main", return_value=0) as fake:
                    code, _out, err = run_main(["undo", folder])
                self.assertEqual(code, 0, err)
                fake.assert_called_once_with(["undo", folder])
                self.assertNotIn("No undo list", err)
                with mock.patch.object(target, "main", return_value=0) as fake:
                    code, _out, err = run_main(["undo", folder, "--yes"])
                self.assertEqual(code, 0, err)
                fake.assert_called_once_with(["undo", folder, "--yes"])
                # the undo list itself works too
                with mock.patch.object(target, "main", return_value=0) as fake:
                    run_main(["undo", os.path.join(folder, journal)])
                fake.assert_called_once_with(["undo", os.path.join(folder, journal)])

    def test_the_modules_exit_code_is_passed_on(self):
        from plexfixer import split
        folder = self.make_run("split", "plex-fixer-split-undo.jsonl")
        with mock.patch.object(split, "main", return_value=4):
            code, _out, _err = run_main(["undo", folder, "--yes"])
        self.assertEqual(code, 4)

    def test_json_mode_names_the_exact_command(self):
        for kind, journal, module in self.KINDS:
            with self.subTest(kind=kind):
                folder = self.make_run(kind, journal)
                code, out, _err = run_main(["undo", folder, "--yes", "--json-progress"])
                self.assertEqual(code, cli.EXIT_USAGE)
                last = json.loads(out.splitlines()[-1])
                self.assertEqual(last["event"], "error")
                wanted = 'python3 -m {} undo "{}" --yes'.format(
                    "plexfixer.tv" if kind == "tv" else module, folder)
                self.assertIn(wanted, last["message"])

    def test_a_real_intake_run_is_put_back_through_plexfixer_undo(self):
        inbox = os.path.join(self.tmp, "Downloads")
        library = os.path.join(self.tmp, "Movies")
        os.makedirs(inbox)
        os.makedirs(os.path.join(library, "Heat (1995)"))
        dst = os.path.join(library, "Heat (1995)", "Heat (1995).mkv")
        with open(dst, "wb") as fh:
            fh.write(b"x" * 10)
        src = os.path.join(inbox, "heat.1995.mkv")
        folder = os.path.join(self.tmp, "holding", "2026-11-06_09-00-00 intake")
        write_journal(folder, "plex-fixer-intake-undo.jsonl", [
            {"type": "header", "kind": "intake", "inbox": inbox, "library": library,
             "created_at": "2026-11-06T09:00:00"},
            {"type": "intent", "i": 1, "action": "move", "src": "heat.1995.mkv",
             "dst": "Heat (1995)/Heat (1995).mkv", "size": 10, "method": "move"},
            {"type": "done", "i": 1}])
        code, out, err = run_main(["undo", folder])            # preview
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isfile(dst))
        code, out, err = run_main(["undo", folder, "--yes"])
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isfile(src), out + err)
        self.assertFalse(os.path.exists(dst))

    def test_a_cleanup_run_is_still_undone_here(self):
        folder = os.path.join(self.tmp, "2026-11-05_09-00-00 cleanup")
        write_journal(folder, apply_mod.JOURNAL_NAME,
                      [{"type": "header", "library": os.path.join(self.tmp, "nope")}])
        with mock.patch.object(apply_mod, "undo_run", return_value=0) as fake:
            code, _out, _err = run_main(["undo", folder])
        self.assertEqual(code, 0)
        fake.assert_called_once()

    def test_the_holding_folder_readme_covers_every_run_kind(self):
        holding = os.path.join(self.tmp, "holding")
        os.makedirs(holding)
        apply_mod._holding_readme(holding)
        with open(os.path.join(holding, apply_mod.README_NAME), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("any kind", text)
        self.assertIn("intake", text)
        self.assertIn("undo", text)


# ---------------------------------------------------------------------------
# Bug 6: a run that changed nothing reads as undone
# ---------------------------------------------------------------------------

class EmptyRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-empty-runs-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lib = os.path.join(self.tmp, "Movies")
        self.holding = os.path.join(self.tmp, "holding")
        os.makedirs(self.lib)

    def run_dir(self, name):
        return os.path.join(self.holding, name)

    def test_runs_with_no_items_are_undone_and_say_nothing_to_undo(self):
        header = {"type": "header", "library": self.lib, "inbox": self.tmp,
                  "created_at": "2026-11-06T09:00:00"}
        write_journal(self.run_dir("2026-11-06_09-00-00 intake"),
                      "plex-fixer-intake-undo.jsonl", [dict(header, kind="intake")])
        write_journal(self.run_dir("2026-11-07_09-00-00 tv"), cli.TV_JOURNAL_NAME,
                      [dict(header, created_at="2026-11-07T09:00:00"),
                       {"type": "intent", "i": 1, "op": "mkdir"}, {"type": "done", "i": 1}])
        write_journal(self.run_dir("2026-11-08_09-00-00 cleanup"), apply_mod.JOURNAL_NAME,
                      [dict(header, created_at="2026-11-08T09:00:00")])
        write_journal(self.run_dir("2026-11-09_09-00-00 artwork"),
                      "plex-fixer-artwork-undo.jsonl",
                      [dict(header, created_at="2026-11-09T09:00:00")])
        runs = cli.collect_runs(self.holding, self.lib)
        self.assertEqual(len(runs), 4)
        for run in runs:
            with self.subTest(kind=run["kind"]):
                self.assertEqual(run["items"], 0)
                self.assertTrue(run["undone"])
                self.assertTrue(run["nothing_to_undo"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.print_history(self.lib, self.holding, runs)
        self.assertIn("nothing to undo", out.getvalue())
        self.assertNotIn("not undone", out.getvalue())

    def test_a_run_cut_off_half_way_is_not_reported_as_empty(self):
        header = {"type": "header", "library": self.lib, "inbox": self.tmp,
                  "created_at": "2026-11-06T09:00:00"}
        write_journal(self.run_dir("2026-11-06_09-00-00 intake"),
                      "plex-fixer-intake-undo.jsonl",
                      [dict(header, kind="intake"),
                       {"type": "intent", "i": 1, "action": "move", "src": "/a", "dst": "/b"}])
        write_journal(self.run_dir("2026-11-07_09-00-00 cleanup"), apply_mod.JOURNAL_NAME,
                      [dict(header, created_at="2026-11-07T09:00:00"),
                       {"type": "intent", "i": 1, "rel": "A/a.mkv", "hold_rel": "A/a.mkv",
                        "size": 1, "kind": "file", "category": "junk"}])
        write_journal(self.run_dir("2026-11-08_09-00-00 tv"), cli.TV_JOURNAL_NAME,
                      [dict(header, created_at="2026-11-08T09:00:00"),
                       {"type": "intent", "i": 1, "op": "to_holding", "size": 7}])
        tidy = self.run_dir("2026-11-09_09-00-00 tidy")
        write_journal(tidy, "plex-fixer-tidy-undo.jsonl",
                      [dict(header, kind="tidy", created_at="2026-11-09T09:00:00"),
                       # only the first step of a capitals rename was written (cut off)
                       {"type": "intent", "i": 1, "action": "dirmove", "case_step": 1,
                        "unit": "u1", "rel": "heat (1995)", "dst": "heat (1995).pf-tmp",
                        "size": 0},
                       {"type": "done", "i": 1}])
        runs = cli.collect_runs(self.holding, self.lib)
        self.assertEqual(sorted(r["kind"] for r in runs), ["cleanup", "intake", "tidy", "tv"])
        for run in runs:
            with self.subTest(kind=run["kind"]):
                self.assertNotIn("problem", run)
                self.assertFalse(run["undone"])
                self.assertFalse(run["nothing_to_undo"])

    def test_a_damaged_list_still_reads_as_not_undone(self):
        folder = self.run_dir("2026-11-06_09-00-00 tidy")
        os.makedirs(folder)
        with open(os.path.join(folder, "plex-fixer-tidy-undo.jsonl"), "w") as fh:
            fh.write("not json\n")
        (run,) = cli.collect_runs(self.holding)
        self.assertIn("problem", run)
        self.assertFalse(run["undone"])


# ---------------------------------------------------------------------------
# Bug 7: a clean-up undo blocked by a later run names the later runs
# ---------------------------------------------------------------------------

class LaterRunsHintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-later-runs-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lib = os.path.join(self.tmp, "Movies")
        self.holding = os.path.join(self.lib, "_Plex Fixer Holding")
        os.makedirs(self.lib)

    def cleanup_run(self, stamp, undone=False):
        moved = {"i": 1, "rel": "Gone Folder/a.mkv", "hold_rel": "Gone Folder/a.mkv",
                 "size": 10, "kind": "file", "category": "junk"}
        folder = os.path.join(self.holding, stamp + " cleanup")
        recs = [{"type": "header", "library": self.lib,
                 "created_at": stamp[:10] + "T" + stamp[11:].replace("-", ":")},
                dict(moved, type="intent"), dict(moved, type="move")]
        if undone:
            recs.append({"type": "undone", "i": 1})
        write_journal(folder, apply_mod.JOURNAL_NAME, recs)
        os.makedirs(os.path.join(folder, "Gone Folder"), exist_ok=True)
        with open(os.path.join(folder, "Gone Folder", "a.mkv"), "wb") as fh:
            fh.write(b"x" * 10)
        return folder

    def test_the_blocked_item_names_the_later_runs(self):
        old = self.cleanup_run("2026-11-01_10-00-00")
        tidy = os.path.join(self.holding, "2026-11-02_10-00-00 tidy")
        os.makedirs(tidy)
        with open(os.path.join(tidy, "plex-fixer-tidy-undo.jsonl"), "w") as fh:
            fh.write("not json\n")                     # unreadable: still counts as not undone
        self.cleanup_run("2026-11-03_10-00-00", undone=True)    # undone: not named
        lines = []
        apply_mod.undo_run(old, yes=False, out=lines.append)
        text = "\n".join(lines)
        self.assertNotIn("undo the later clean-up first", text)
        self.assertIn("undo the later runs first", text)
        self.assertIn('the tidy-up "2026-11-02_10-00-00 tidy"', text)
        self.assertNotIn("2026-11-03_10-00-00 cleanup", text)

    def test_without_readable_later_runs_the_hint_is_generic(self):
        old = self.cleanup_run("2026-11-01_10-00-00")
        lines = []
        apply_mod.undo_run(old, yes=False, out=lines.append)
        self.assertIn("undo the later runs (tidy-up / clean-up) first", "\n".join(lines))


# ---------------------------------------------------------------------------
# Bug 24: Stop / SIGTERM during a scan leaves no ffprobe running
# ---------------------------------------------------------------------------

SLOW_FFPROBE = """#!/bin/sh
# A fake ffprobe that hangs like one reading from very slow storage.
echo $$ >> "{pids}"
exec sleep 40
"""


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie still answers kill(0); ask ps for its state
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                           text=True, timeout=10).stdout.strip()
    return bool(state) and not state.startswith("Z")


@unittest.skipUnless(POSIX and shutil.which("sleep"), "needs a POSIX shell")
class StopLeavesNoFfprobeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-stop-ffprobe-")
        self.pids = os.path.join(self.tmp, "pids.txt")
        self.fake = os.path.join(self.tmp, "ffprobe")
        with open(self.fake, "w") as fh:
            fh.write(SLOW_FFPROBE.format(pids=self.pids))
        os.chmod(self.fake, 0o755)
        self.procs = []
        self.addCleanup(self._clean)

    def _clean(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        for pid in self.read_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        shutil.rmtree(self.tmp, True)

    def read_pids(self):
        try:
            with open(self.pids) as fh:
                return [int(x) for x in fh.read().split() if x.strip()]
        except OSError:
            return []

    def wait_for_pids(self, n, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if len(self.read_pids()) >= n:
                return self.read_pids()
            time.sleep(0.1)
        self.fail("the fake ffprobe did not start {} times".format(n))

    def assert_all_gone(self, seconds=10):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if not any(_alive(p) for p in self.read_pids()):
                return
            time.sleep(0.1)
        self.fail("ffprobe still running: {}".format([p for p in self.read_pids() if _alive(p)]))

    def make_videos(self, folder, n, tv=False):
        for k in range(n):
            if tv:
                d = os.path.join(folder, "Show", "Season 01")
                name = "Show - S01E{:02d}.mkv".format(k + 1)
            else:
                d = os.path.join(folder, "Movie {} (19{:02d})".format(k, 50 + k))
                name = "Movie {} (19{:02d}).mkv".format(k, 50 + k)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name), "wb") as fh:
                fh.write(b"\0" * 4096)

    # -- in-process --------------------------------------------------------

    def test_stop_running_probes_ends_probe_many_at_once(self):
        files = []
        for k in range(3):
            p = os.path.join(self.tmp, "v{}.mkv".format(k))
            with open(p, "wb") as fh:
                fh.write(b"\0")
            files.append((p, 1, 0.0))
        timer = threading.Thread(target=lambda: (self.wait_for_pids(3),
                                                 probe_mod.stop_running_probes()))
        timer.start()
        start = time.monotonic()
        results = probe_mod.probe_many(files, self.fake, workers=3, timeout_s=60)
        timer.join(30)
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(len(results), 3)
        for info in results.values():
            self.assertFalse(info.ok)
            self.assertTrue(info.error.startswith(probe_mod.ERR_STOPPED), info.error)
            self.assertFalse(probe_mod._is_cacheable(info))
        self.assert_all_gone()
        self.assertEqual(probe_mod.running_probe_count(), 0)
        # a later probe_file call of its own is not held back by that stop
        ok_probe = os.path.join(self.tmp, "ok")
        with open(ok_probe, "w") as fh:
            fh.write("#!/bin/sh\necho '{}'\n")
        os.chmod(ok_probe, 0o755)
        info = probe_mod.probe_file(files[0][0], ok_probe, timeout_s=10)
        self.assertNotIn(probe_mod.ERR_STOPPED, info.error or "")

    def test_timeout_kills_the_whole_process_group(self):
        script = os.path.join(self.tmp, "forking")
        with open(script, "w") as fh:
            fh.write('#!/bin/sh\nsleep 40 &\necho $! >> "{}"\nwait\n'.format(self.pids))
        os.chmod(script, 0o755)
        video = os.path.join(self.tmp, "v.mkv")
        open(video, "wb").close()
        info = probe_mod.probe_file(video, script, timeout_s=1)
        self.assertTrue(info.error.startswith(probe_mod.ERR_TIMEOUT), info.error)
        self.assert_all_gone()

    # -- real processes ------------------------------------------------------

    def start_engine(self, argv):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.Popen([sys.executable, "-B", "-m"] + argv, cwd=ROOT, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        self.procs.append(proc)
        return proc

    def finish(self, proc, seconds=20):
        try:
            out, err = proc.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=10)
            self.fail("the engine did not stop within {} s".format(seconds))
        return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def movie_scan(self, json_progress=True):
        lib = os.path.join(self.tmp, "Movies")
        self.make_videos(lib, 3)
        argv = ["plexfixer", "scan", lib, "--ffprobe", self.fake, "--workers", "3",
                "--out", os.path.join(self.tmp, "report"), "--home", self.tmp, "--no-open"]
        return argv + (["--json-progress"] if json_progress else [])

    def tv_scan(self):
        folder = os.path.join(self.tmp, "TV")
        self.make_videos(folder, 3, tv=True)
        return ["plexfixer.tv", "scan", folder, "--ffprobe", self.fake, "--workers", "3",
                "--out", os.path.join(self.tmp, "tv-report"),
                "--cache-dir", os.path.join(self.tmp, "cache"), "--json-progress"]

    def check_stop(self, argv, sig, label):
        proc = self.start_engine(argv)
        self.wait_for_pids(3)
        start = time.monotonic()
        proc.send_signal(sig)
        code, out, err = self.finish(proc)
        self.assertEqual(code, cli.EXIT_INTERRUPTED, label + "\n" + out + err)
        self.assertLess(time.monotonic() - start, 15, label)
        self.assert_all_gone()
        return out, err

    def test_sigterm_during_a_movie_scan(self):
        out, _err = self.check_stop(self.movie_scan(), signal.SIGTERM, "scan SIGTERM")
        self.assertEqual(json.loads(out.splitlines()[-1])["event"], "error")

    def test_stop_sigint_during_a_movie_scan(self):
        self.check_stop(self.movie_scan(), signal.SIGINT, "scan SIGINT")

    def test_sigterm_during_a_plain_movie_scan(self):
        self.check_stop(self.movie_scan(json_progress=False), signal.SIGTERM, "plain SIGTERM")

    def test_sigterm_during_a_tv_scan(self):
        out, _err = self.check_stop(self.tv_scan(), signal.SIGTERM, "tv SIGTERM")
        self.assertEqual(json.loads(out.splitlines()[-1])["event"], "error")

    def test_a_second_sigterm_is_a_hard_stop_that_kills_the_children(self):
        # A helper whose first SIGTERM only sets a stop flag (like the moves do) and
        # then keeps waiting: only the second SIGTERM can end it.
        helper = os.path.join(self.tmp, "helper.py")
        with open(helper, "w") as fh:
            fh.write(textwrap.dedent('''
                import signal, sys, time
                sys.path.insert(0, {root!r})
                from plexfixer import probe
                signal.signal(signal.SIGINT, lambda s, f: None)   # a stop flag that is ignored
                probe.install_stop_signals(hard_stop_on_second=True, exit_code=130)
                def go():
                    probe.probe_file({video!r}, {fake!r}, timeout_s=60)
                if __name__ == "__main__":
                    import threading
                    t = threading.Thread(target=go, daemon=True)
                    t.start()
                    deadline = time.monotonic() + 40
                    while time.monotonic() < deadline:
                        time.sleep(0.1)
                        if probe.running_probe_count() == 0 and not t.is_alive():
                            t = threading.Thread(target=go, daemon=True)
                            t.start()
                    sys.exit(0)
            ''').format(root=ROOT, video=os.path.join(self.tmp, "v.mkv"), fake=self.fake))
        open(os.path.join(self.tmp, "v.mkv"), "wb").close()
        proc = subprocess.Popen([sys.executable, "-B", helper], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.procs.append(proc)
        self.wait_for_pids(1)
        proc.send_signal(signal.SIGTERM)
        self.wait_for_pids(2)              # the first SIGTERM killed it; it probed again
        proc.send_signal(signal.SIGTERM)
        code, _out, err = self.finish(proc)
        self.assertEqual(code, 130, err)
        self.assert_all_gone()

    def test_apply_commands_never_hard_stop(self):
        restore = cli._sigterm_like_ctrl_c("apply")
        try:
            handler = signal.getsignal(signal.SIGTERM)
            hits = []
            old_int = signal.signal(signal.SIGINT, lambda s, f: hits.append(s))
            try:
                with mock.patch.object(os, "_exit") as hard:
                    handler(signal.SIGTERM, None)
                    handler(signal.SIGTERM, None)
                hard.assert_not_called()
                self.assertEqual(len(hits), 2)         # both went to the moves' stop flag
            finally:
                signal.signal(signal.SIGINT, old_int)
        finally:
            restore()


if __name__ == "__main__":
    unittest.main()
