"""Tests for plexfixer.health (deep check for damaged videos).

Real-clip tests make tiny clips with ffmpeg inside a TemporaryDirectory (skipped
when ffmpeg or its lavfi test sources are missing): a good one, a copy cut in
half, random bytes named .mkv and a copy with garbage in the middle. Timeout and
cancel paths use a mocked subprocess.Popen and small stub programs. Nothing
outside the temporary folders is read or written, and every test checks that
no ffmpeg / stub process it started is left running.
"""
import _thread
import io
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from plexfixer import health

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FFMPEG = health.find_ffmpeg()
FFPROBE = health.find_ffprobe_near(FFMPEG) if FFMPEG else None
CLIP_SECONDS = 66
POSIX = os.name != "nt"


def _make_clip(path, seconds=CLIP_SECONDS):
    """A tiny real video (96x64, 10 fps mpeg4 + aac) of `seconds` seconds."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y",
           "-f", "lavfi", "-i", "testsrc=duration={}:size=96x64:rate=10".format(seconds),
           "-f", "lavfi", "-i", "sine=frequency=440:duration={}".format(seconds),
           "-c:v", "mpeg4", "-g", "10", "-q:v", "8", "-c:a", "aac", "-b:a", "24k", "-shortest", path]
    subprocess.run(cmd, check=True, timeout=60, stdin=subprocess.DEVNULL, capture_output=True)


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_gone(pids, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not any(_alive(p) for p in pids):
            return True
        time.sleep(0.05)
    return not any(_alive(p) for p in pids)


def _procs_mentioning(text):
    """`ps` lines (other than ps itself) whose command line contains `text`."""
    if not POSIX:
        return []
    out = subprocess.run(["ps", "-Ao", "pid,args"], capture_output=True, text=True, timeout=20).stdout
    return [ln for ln in out.splitlines()[1:] if text in ln and " ps -Ao" not in ln]


def _write_stub(path, body):
    with open(path, "w") as fh:
        fh.write("#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


PROBE_JSON = {"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080}],
              "format": {"duration": "100.0", "format_name": "matroska,webm"}}


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

class PlanWindowTests(unittest.TestCase):
    def test_long_video_gets_start_middle_end(self):
        wins = health.plan_windows(100.0, 20)
        self.assertEqual([w.name for w in wins], ["start", "middle", "end"])
        self.assertEqual([w.start_s for w in wins], [0.0, 40.0, 80.0])
        self.assertEqual([w.length_s for w in wins], [20, 20, 20])
        self.assertEqual(wins[-1].expected_s, 20.0)

    def test_short_video_is_decoded_whole(self):
        wins = health.plan_windows(45.0, 20)
        self.assertEqual(len(wins), 1)
        self.assertEqual((wins[0].name, wins[0].start_s, wins[0].expected_s), ("whole", 0.0, 45.0))

    def test_unknown_length_checks_only_the_start(self):
        for duration in (None, 0, -3):
            wins = health.plan_windows(duration, 20)
            self.assertEqual([(w.name, w.start_s, w.expected_s) for w in wins], [("start", 0.0, None)])

    def test_window_command_seeks_before_input(self):
        win = health.Window("middle", 40.0, 20.0, 20.0)
        cmd = health.ffmpeg_window_cmd("/x/ffmpeg", "file:/lib/a.mkv", win, 120)
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        self.assertLess(cmd.index("-threads"), cmd.index("-i"))
        self.assertEqual(cmd[cmd.index("-t") + 1], "20.000")
        self.assertEqual(cmd[cmd.index("-v") + 1], "error")
        self.assertEqual(cmd[-3:], ["-f", "null", "-"])
        for flag in ("-nostdin", "-sn", "-dn"):
            self.assertIn(flag, cmd)
        self.assertNotIn("-ss", health.ffmpeg_window_cmd("ffmpeg", "file:a", health.Window("start", 0.0, 20, 20), 9))

    def test_workers_are_bounded(self):
        self.assertEqual(health.clamp_workers(None), 2)
        self.assertEqual(health.clamp_workers(0), 2)
        self.assertEqual(health.clamp_workers(1), 1)
        self.assertEqual(health.clamp_workers(16), 4)


class ParseTests(unittest.TestCase):
    def test_progress_last_time_and_frames(self):
        text = ("frame=50\nout_time_us=5000000\nout_time_ms=5000000\nprogress=continue\n"
                "frame=100\nout_time_us=9988000\nprogress=end\n")
        self.assertEqual(health.parse_progress(text), (9.988, 100))

    def test_progress_nothing_decoded(self):
        self.assertEqual(health.parse_progress("frame=0\nout_time_us=N/A\nprogress=end\n"), (0.0, 0))
        self.assertEqual(health.parse_progress(""), (0.0, None))

    def test_errors_counted_repeats_added_addresses_and_paths_removed(self):
        stderr = ("[in#0/matroska,webm @ 0x7784c3c000] File ended prematurely at pos. 1 (0x1) "
                  "in file:/lib/Movie.mkv\n    Last message repeated 3 times\n")
        counted, raw, messages = health.analyse_errors(stderr, seeked=True, target="file:/lib/Movie.mkv",
                                                       display="Movie.mkv")
        self.assertEqual((counted, raw), (4, 4))
        self.assertEqual(messages, ["[in#0/matroska,webm] File ended prematurely at pos. 1 (0x1) in Movie.mkv"])

    def test_seek_noise_ignored_only_after_a_seek(self):
        stderr = ("[hevc @ 0x1] Could not find ref with POC 12\nLast message repeated 2 times\n"
                  "[h264 @ 0x2] error while decoding MB 3 4\n")
        self.assertEqual(health.analyse_errors(stderr, seeked=True)[:2], (1, 4))
        self.assertEqual(health.analyse_errors(stderr, seeked=False)[:2], (4, 4))


class JudgeTests(unittest.TestCase):
    def _vh(self, windows, duration=7200.0):
        vh = health.VideoHealth(relpath="m.mkv", duration_s=duration)
        vh.windows = windows
        return vh.finish(*health._judge(vh, 120))

    def _w(self, name, start, decoded, expected=20.0, errors=0, exit_code=0, timed_out=False):
        return health.WindowResult(name, start, 20.0, expected, decoded_s=decoded, errors=errors,
                                   raw_errors=errors, exit_code=exit_code, timed_out=timed_out)

    def test_end_missing_between_windows(self):
        vh = self._vh([self._w("start", 0, 20), self._w("middle", 3590, 20), self._w("end", 7180, 0)])
        self.assertEqual(vh.status, health.STATUS_DAMAGED)
        self.assertIn("stops somewhere between 1:00:10 and 1:59:40", vh.problems[0])
        self.assertEqual(vh.played_to_s, 3610)
        self.assertEqual(len(vh.problems), 1)

    def test_minor_shortfall_at_the_end_is_fine(self):
        vh = self._vh([self._w("start", 0, 20), self._w("middle", 3590, 20), self._w("end", 7180, 19.2)])
        self.assertTrue(vh.ok)
        self.assertEqual(vh.problems, [])

    def test_timeout_is_unchecked_not_damaged(self):
        vh = self._vh([self._w("start", 0, 20), self._w("middle", 3590, 3, timed_out=True),
                       self._w("end", 7180, 20)])
        self.assertEqual(vh.status, health.STATUS_UNCHECKED)
        self.assertFalse(vh.ok)
        self.assertIn("Couldn't finish checking the part in the middle", vh.problems[0])
        self.assertEqual(vh.checked_windows, 2)

    def test_ffmpeg_stopped_by_a_signal_is_unchecked_not_ends_early(self):
        # exit 255 = ffmpeg caught SIGINT / SIGTERM / SIGXCPU (-timelimit) and stopped early
        vh = self._vh([self._w("start", 0, 20), self._w("middle", 3590, 20),
                       self._w("end", 7180, 4, exit_code=255)])
        self.assertEqual(vh.status, health.STATUS_UNCHECKED, vh.problems)
        self.assertIn("interrupted", vh.problems[0])
        vh = self._vh([self._w("start", 0, 2, exit_code=-9)], duration=None)
        self.assertEqual(vh.status, health.STATUS_UNCHECKED)

    def test_unknown_length_and_nothing_plays_is_damage(self):
        vh = self._vh([self._w("start", 0, 0, expected=None)], duration=None)
        self.assertEqual(vh.status, health.STATUS_DAMAGED)
        self.assertEqual(vh.problems, ["Nothing plays at the start."])
        vh = self._vh([self._w("start", 0, 12.5, expected=None)], duration=None)
        self.assertTrue(vh.ok)

    def test_errors_in_middle_are_damage(self):
        vh = self._vh([self._w("start", 0, 20), self._w("middle", 3590, 20, errors=7),
                       self._w("end", 7180, 20)])
        self.assertEqual(vh.status, health.STATUS_DAMAGED)
        self.assertEqual(vh.problems, ["Damaged picture or sound in the middle (7 decoding errors)."])
        self.assertEqual(vh.decode_errors, 7)


class PlanInputTests(unittest.TestCase):
    def test_movie_and_tv_plans(self):
        plan = {"root": "/lib", "operations": [], "scan": {"units": [
            {"videos": [{"relpath": "A (2000)/A.mkv"}, {"relpath": "A (2000)/A-cd2.mkv"}]},
            {"videos": [{"relpath": "B.iso"}]},
            {"videos": [{"relpath": "../escape.mkv"}, {"relpath": "/abs.mkv"}, {"relpath": "A (2000)/A.mkv"}]},
        ]}}
        root, jobs, skipped = health.jobs_from_plan(plan)
        self.assertEqual(root, "/lib")
        self.assertEqual([j.relpath for j in jobs], ["A (2000)/A.mkv", "A (2000)/A-cd2.mkv"])
        self.assertEqual(jobs[0].abs_path, os.path.join("/lib", "A (2000)", "A.mkv"))
        self.assertEqual([s["relpath"] for s in skipped], ["B.iso"])
        tv = {"root": "/tv", "shows": [{"seasons": [{"episodes": [{"current": "S/Season 1/e1.mkv"}]}]}]}
        self.assertEqual([j.relpath for j in health.jobs_from_plan(tv)[1]], ["S/Season 1/e1.mkv"])

    def test_plan_without_root_is_usage_error(self):
        with self.assertRaises(health.UsageError):
            health.jobs_from_plan({"scan": {"units": []}})


# ---------------------------------------------------------------------------
# Timeouts (mocked subprocess)
# ---------------------------------------------------------------------------

class FakePopen:
    """Stands in for subprocess.Popen: ffprobe answers, ffmpeg never finishes until killed."""

    instances = []
    probe_hangs = False

    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        self.kwargs = kwargs
        self.killed = False
        self.returncode = None
        self.timeouts = []
        self.is_probe = "-show_format" in cmd
        self.stdout = self.stderr = None
        FakePopen.instances.append(self)

    def communicate(self, timeout=None):
        self.timeouts.append(timeout)
        if self.is_probe and not FakePopen.probe_hangs:
            self.returncode = 0
            return json.dumps(PROBE_JSON).encode(), b""
        if not self.killed:
            raise subprocess.TimeoutExpired(self.cmd, timeout)
        self.returncode = -9
        return b"", b""

    def kill(self):
        self.killed = True

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = -9
        return self.returncode


class TimeoutTests(unittest.TestCase):
    def setUp(self):
        FakePopen.instances = []
        FakePopen.probe_hangs = False
        self.tmp = tempfile.TemporaryDirectory(prefix="plexfixer-health-to-")
        self.video = os.path.join(self.tmp.name, "Slow Movie.mkv")
        with open(self.video, "wb") as fh:
            fh.write(b"\0" * 1024)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_window_times_out_is_killed_and_reaped(self):
        with mock.patch("plexfixer.health.subprocess.Popen", FakePopen):
            vh = health.check_video(self.video, "Slow Movie.mkv", "/fake/ffmpeg", "/fake/ffprobe",
                                    window_s=20, timeout_s=7)
        self.assertEqual(vh.status, health.STATUS_UNCHECKED)
        self.assertFalse(vh.ok)
        self.assertEqual(vh.duration_s, 100.0)
        self.assertEqual([w.name for w in vh.windows], ["start", "middle", "end"])
        self.assertTrue(all(w.timed_out for w in vh.windows))
        self.assertEqual(vh.checked_windows, 0)
        self.assertEqual(len(vh.problems), 3)
        self.assertTrue(all("Couldn't finish checking" in p for p in vh.problems))
        decoders = [p for p in FakePopen.instances if not p.is_probe]
        self.assertEqual(len(decoders), 3)
        for proc in decoders:
            self.assertTrue(proc.killed)
            self.assertEqual(proc.timeouts[0], 7)          # the wall-clock timeout was used
            self.assertIsNotNone(proc.returncode)         # reaped after the kill
            self.assertIs(proc.kwargs.get("stdin"), subprocess.DEVNULL)
        self.assertIn("-timelimit", decoders[0].cmd)

    def test_ffprobe_timeout_is_unchecked(self):
        FakePopen.probe_hangs = True
        with mock.patch("plexfixer.health.subprocess.Popen", FakePopen):
            vh = health.check_video(self.video, "Slow Movie.mkv", "/fake/ffmpeg", "/fake/ffprobe",
                                    timeout_s=3)
        self.assertEqual(vh.status, health.STATUS_UNCHECKED)
        self.assertIn("Couldn't read the file's details within 3 s", vh.problems[0])
        self.assertEqual(vh.windows, [])
        self.assertTrue(FakePopen.instances[0].killed)

    def test_ffmpeg_cannot_start(self):
        def boom(*args, **kwargs):
            if "-show_format" in args[0]:
                return FakePopen(*args, **kwargs)
            raise FileNotFoundError(2, "No such file or directory")
        with mock.patch("plexfixer.health.subprocess.Popen", side_effect=boom):
            vh = health.check_video(self.video, "Slow Movie.mkv", "/fake/ffmpeg", "/fake/ffprobe")
        self.assertEqual(vh.status, health.STATUS_UNCHECKED)
        self.assertIn("ffmpeg couldn't be started (No such file or directory)", vh.problems[0])


# ---------------------------------------------------------------------------
# Cancelling (real child processes; POSIX only)
# ---------------------------------------------------------------------------

@unittest.skipUnless(POSIX, "uses /bin/sh stubs and signals")
class CancelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="plexfixer-health-cancel-")
        self.piddir = os.path.join(self.tmp.name, "pids")
        os.makedirs(self.piddir)
        self.lib = os.path.join(self.tmp.name, "Library")
        os.makedirs(self.lib)
        for name in ("A (2001).mkv", "B (2002).mkv", "C (2003).mkv"):
            with open(os.path.join(self.lib, name), "wb") as fh:
                fh.write(b"not really a video, the stubs never read it")
        self.ffmpeg = os.path.join(self.tmp.name, "stub-ffmpeg")
        _write_stub(self.ffmpeg, 'echo $$ > "{}/$$.pid"\nexec /bin/sleep 30\n'.format(self.piddir))
        self.ffprobe = os.path.join(self.tmp.name, "stub-ffprobe")
        _write_stub(self.ffprobe, "cat <<'EOF'\n{}\nEOF\n".format(json.dumps(PROBE_JSON)))

    def tearDown(self):
        pids = self._pids()
        for pid in pids:                       # never leave a stub behind, even when a test fails
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        self.tmp.cleanup()

    def _pids(self):
        try:
            return [int(n.split(".")[0]) for n in os.listdir(self.piddir) if n.endswith(".pid")]
        except (OSError, ValueError):
            return []

    def _wait_for_pids(self, count, seconds=20.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            pids = self._pids()
            if len(pids) >= count:
                time.sleep(0.2)                # let the stub reach its exec
                return pids
            time.sleep(0.05)
        self.fail("the stub ffmpeg never started")

    def test_cancel_kills_a_running_child_and_blocks_new_ones(self):
        children = health.ChildProcesses()
        box = {}

        def worker():
            try:
                box["result"] = children.run([self.ffmpeg], timeout_s=60)
            except health.Cancelled:
                box["cancelled"] = True

        thread = threading.Thread(target=worker)
        thread.start()
        pid = self._wait_for_pids(1)[0]
        self.assertEqual(children.running(), 1)
        started = time.monotonic()
        children.cancel()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(box.get("cancelled"))
        self.assertTrue(_wait_gone([pid]))
        self.assertEqual(children.running(), 0)
        with self.assertRaises(health.Cancelled):
            children.run([self.ffmpeg], timeout_s=5)
        self.assertEqual(len(self._pids()), 1)    # nothing new was started

    def test_real_timeout_kills_the_child(self):
        children = health.ChildProcesses()
        started = time.monotonic()
        result = children.run([self.ffmpeg], timeout_s=0.5)
        self.assertTrue(result.timed_out)
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(_wait_gone(self._wait_for_pids(1)))

    def test_ctrl_c_in_check_many_kills_workers_children(self):
        jobs, _ = health.jobs_from_folder(self.lib)
        stop = threading.Event()
        box = {}

        def watcher():                         # "press Ctrl-C" once both workers run ffmpeg
            deadline = time.monotonic() + 20
            while not stop.is_set() and time.monotonic() < deadline:
                if len(self._pids()) >= 2:
                    time.sleep(0.2)
                    box["interrupted_at"] = time.monotonic()
                    _thread.interrupt_main()
                    return
                time.sleep(0.05)
            box["gave_up"] = True
            _thread.interrupt_main()

        thread = threading.Thread(target=watcher, daemon=True)
        thread.start()
        try:
            with self.assertRaises(KeyboardInterrupt):
                health.check_many(jobs, self.ffmpeg, self.ffprobe, workers=2, timeout_s=60)
        finally:
            stop.set()
            thread.join(5)
        self.assertNotIn("gave_up", box)
        self.assertLess(time.monotonic() - box["interrupted_at"], 10)
        pids = self._pids()
        self.assertEqual(len(pids), 2)            # two workers, one window each, nothing after
        self.assertTrue(_wait_gone(pids))

    def _run_cli_and_signal(self, sig):
        out_dir = os.path.join(self.tmp.name, "out-{}".format(int(sig)))
        env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
        cmd = [sys.executable, "-B", "-m", "plexfixer.health", "check", self.lib, "--out", out_dir,
               "--json-progress", "--ffmpeg", self.ffmpeg, "--ffprobe", self.ffprobe, "--workers", "2"]
        proc = subprocess.Popen(cmd, cwd=PROJECT, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            pids = self._wait_for_pids(2)
            proc.send_signal(sig)
            out, err = proc.communicate(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        return proc.returncode, out.decode(), err.decode(), pids, out_dir

    def test_cli_sigint_and_sigterm_stop_cleanly_without_orphans(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig):
                for name in os.listdir(self.piddir):
                    os.remove(os.path.join(self.piddir, name))
                code, out, err, pids, out_dir = self._run_cli_and_signal(sig)
                self.assertEqual(code, 130, err)
                self.assertTrue(_wait_gone(pids), "ffmpeg stubs still running: {}".format(pids))
                events = [json.loads(line) for line in out.splitlines() if line.strip()]
                self.assertTrue(events)
                self.assertEqual(events[-1]["event"], "error")
                self.assertEqual(events[-1]["exit"], 130)
                with open(os.path.join(out_dir, "health.json"), encoding="utf-8") as fh:
                    doc = json.load(fh)
                self.assertTrue(doc["cancelled"])
                self.assertFalse(doc["complete"])


# ---------------------------------------------------------------------------
# Real clips made with ffmpeg
# ---------------------------------------------------------------------------

@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class RealClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="plexfixer-health-clips-")
        cls.lib = os.path.join(cls.tmpdir, "Movies")
        for folder in ("Good (2020)", "Cut (2020)", "Noise (2020)", "Garbled (2020)", ".hidden",
                       "_Plex Fixer Holding", "Disc (2001)"):
            os.makedirs(os.path.join(cls.lib, folder))
        cls.good = os.path.join(cls.lib, "Good (2020)", "Good (2020).mkv")
        try:
            _make_clip(cls.good)
        except (subprocess.SubprocessError, OSError) as exc:
            shutil.rmtree(cls.tmpdir, ignore_errors=True)
            raise unittest.SkipTest("ffmpeg could not make a test clip ({})".format(exc))
        with open(cls.good, "rb") as fh:
            data = fh.read()
        cls.cut = os.path.join(cls.lib, "Cut (2020)", "Cut (2020).mkv")
        with open(cls.cut, "wb") as fh:
            fh.write(data[: len(data) // 2])                   # an incomplete download
        rng = random.Random(20261126)
        cls.noise = os.path.join(cls.lib, "Noise (2020)", "Noise (2020).mkv")
        with open(cls.noise, "wb") as fh:
            fh.write(bytes(rng.getrandbits(8) for _ in range(200_000)))
        garbled = bytearray(data)
        a, b = int(len(data) * 0.40), int(len(data) * 0.60)
        garbled[a:b] = bytes(rng.getrandbits(8) for _ in range(b - a))
        cls.garbled = os.path.join(cls.lib, "Garbled (2020)", "Garbled (2020).mkv")
        with open(cls.garbled, "wb") as fh:
            fh.write(bytes(garbled))
        for junk in (os.path.join(cls.lib, "Good (2020)", "._Good (2020).mkv"),
                     os.path.join(cls.lib, ".hidden", "Secret.mkv"),
                     os.path.join(cls.lib, "_Plex Fixer Holding", "Old.mkv")):
            with open(junk, "wb") as fh:
                fh.write(b"\0" * 4096)
        with open(os.path.join(cls.lib, "Disc (2001)", "Disc.iso"), "wb") as fh:
            fh.write(b"\0" * 4096)
        # MP4 copies (outside the library folder above): index at the end / at the front
        cls.extra = os.path.join(cls.tmpdir, "Extra")
        os.makedirs(cls.extra)
        cls.mp4_cut = cls.mp4_fast_cut = None
        for name, flags in (("plain.mp4", []), ("fast.mp4", ["-movflags", "+faststart"])):
            path = os.path.join(cls.extra, name)
            try:
                subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", cls.good,
                                "-c", "copy"] + flags + [path], check=True, timeout=60,
                               stdin=subprocess.DEVNULL, capture_output=True)
            except (subprocess.SubprocessError, OSError):
                continue
            with open(path, "rb") as fh:
                mp4 = fh.read()
            cut = os.path.join(cls.extra, "cut-" + name)
            with open(cut, "wb") as fh:
                fh.write(mp4[: len(mp4) // 2])
            if flags:
                cls.mp4_fast_cut = cut
            else:
                cls.mp4_cut = cut

    @classmethod
    def tearDownClass(cls):
        leftovers = _procs_mentioning(cls.tmpdir)
        shutil.rmtree(cls.tmpdir, ignore_errors=True)
        if leftovers:
            raise AssertionError("processes left running: {}".format(leftovers))

    def check(self, path):
        return health.check_video(path, os.path.relpath(path, self.lib).replace(os.sep, "/"),
                                  FFMPEG, FFPROBE, window_s=20, timeout_s=60)

    def test_good_clip_is_ok(self):
        vh = self.check(self.good)
        self.assertEqual(vh.status, health.STATUS_OK, vh.to_dict())
        self.assertTrue(vh.ok)
        self.assertEqual(vh.problems, [])
        self.assertEqual(vh.checked_windows, 3)
        self.assertEqual([w.name for w in vh.windows], ["start", "middle", "end"])
        self.assertAlmostEqual(vh.duration_s, CLIP_SECONDS, delta=1.0)
        self.assertGreater(vh.played_to_s, CLIP_SECONDS - 2)
        self.assertEqual(vh.decode_errors, 0)
        self.assertGreater(vh.seconds, 0)

    def test_truncated_copy_ends_early(self):
        vh = self.check(self.cut)
        self.assertEqual(vh.status, health.STATUS_DAMAGED, vh.to_dict())
        self.assertFalse(vh.ok)
        self.assertTrue(vh.problems[0].startswith("Ends early"), vh.problems)
        self.assertIn("incomplete download", vh.problems[0])
        # the header still claims the full length; it really stops near the middle
        self.assertAlmostEqual(vh.duration_s, CLIP_SECONDS, delta=1.0)
        self.assertLess(vh.played_to_s, CLIP_SECONDS * 0.75)
        self.assertGreater(vh.played_to_s, 10)

    def test_random_bytes_do_not_open(self):
        vh = self.check(self.noise)
        self.assertEqual(vh.status, health.STATUS_DAMAGED)
        self.assertEqual(vh.checked_windows, 0)
        self.assertIn("Can't be opened as a video", vh.problems[0])

    def test_garbage_in_the_middle_is_damaged(self):
        vh = self.check(self.garbled)
        self.assertEqual(vh.status, health.STATUS_DAMAGED, vh.to_dict())
        self.assertFalse(vh.ok)

    def test_cut_mp4_with_index_at_the_end_does_not_open(self):
        if not self.mp4_cut:
            self.skipTest("ffmpeg could not make an mp4 copy")
        vh = self.check(self.mp4_cut)
        self.assertEqual(vh.status, health.STATUS_DAMAGED, vh.to_dict())
        self.assertIn("incomplete download", vh.problems[0])
        self.assertEqual(vh.checked_windows, 0)

    def test_cut_mp4_with_index_at_the_front_ends_early(self):
        if not self.mp4_fast_cut:
            self.skipTest("ffmpeg could not make an mp4 copy")
        vh = self.check(self.mp4_fast_cut)
        self.assertEqual(vh.status, health.STATUS_DAMAGED, vh.to_dict())
        self.assertTrue(vh.problems[0].startswith("Ends early"), vh.problems)
        self.assertLess(vh.played_to_s, CLIP_SECONDS * 0.75)

    def test_without_ffprobe_ffmpeg_reads_the_length(self):
        vh = health.check_video(self.good, "Good.mkv", FFMPEG, None, timeout_s=60)
        self.assertEqual(vh.status, health.STATUS_OK, vh.to_dict())
        self.assertAlmostEqual(vh.duration_s, CLIP_SECONDS, delta=1.0)
        self.assertEqual(vh.checked_windows, 3)
        vh = health.check_video(self.cut, "Cut.mkv", FFMPEG, None, timeout_s=60)
        self.assertEqual(vh.status, health.STATUS_DAMAGED)
        self.assertTrue(vh.problems[0].startswith("Ends early"), vh.problems)
        vh = health.check_video(self.noise, "Noise.mkv", FFMPEG, None, timeout_s=60)
        self.assertEqual(vh.status, health.STATUS_DAMAGED)
        self.assertIn("Can't be opened as a video", vh.problems[0])
        if self.mp4_cut:
            vh = health.check_video(self.mp4_cut, "cut.mp4", FFMPEG, None, timeout_s=60)
            self.assertIn("incomplete download", vh.problems[0])

    @unittest.skipUnless(POSIX and hasattr(os, "geteuid") and os.geteuid() != 0, "needs file permissions")
    def test_unreadable_file_is_unchecked_not_damaged(self):
        with tempfile.TemporaryDirectory(prefix="plexfixer-health-perm-") as tmp:
            locked = os.path.join(tmp, "Locked.mkv")
            shutil.copyfile(self.good, locked)
            os.chmod(locked, 0)
            try:
                vh = health.check_video(locked, "Locked.mkv", FFMPEG, FFPROBE)
            finally:
                os.chmod(locked, 0o644)
            self.assertEqual(vh.status, health.STATUS_UNCHECKED, vh.problems)
            self.assertIn("couldn't be read", vh.problems[0])

    def test_empty_and_missing_files(self):
        with tempfile.TemporaryDirectory(prefix="plexfixer-health-empty-") as tmp:
            empty = os.path.join(tmp, "Empty.mkv")
            open(empty, "wb").close()
            vh = health.check_video(empty, "Empty.mkv", FFMPEG, FFPROBE)
            self.assertEqual((vh.status, vh.problems), (health.STATUS_DAMAGED, ["The file is empty (0 bytes)."]))
            vh = health.check_video(os.path.join(tmp, "Gone.mkv"), "Gone.mkv", FFMPEG, FFPROBE)
            self.assertEqual(vh.status, health.STATUS_UNCHECKED)
            self.assertIn("isn't there any more", vh.problems[0])

    def test_folder_listing_skips_hidden_holding_and_appledouble(self):
        jobs, skipped = health.jobs_from_folder(self.lib)
        self.assertEqual([j.relpath for j in jobs], [
            "Cut (2020)/Cut (2020).mkv", "Garbled (2020)/Garbled (2020).mkv",
            "Good (2020)/Good (2020).mkv", "Noise (2020)/Noise (2020).mkv"])
        self.assertEqual(skipped, [{"relpath": "Disc (2001)/Disc.iso",
                                    "reason": "Disc images (.iso) can't be checked."}])

    def test_cli_folder_with_json_progress(self):
        with tempfile.TemporaryDirectory(prefix="plexfixer-health-out-") as out_dir:
            env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1")
            cmd = [sys.executable, "-B", "-m", "plexfixer.health", "check", self.lib, "--out", out_dir,
                   "--json-progress", "--ffmpeg", FFMPEG, "--workers", "2"]
            proc = subprocess.run(cmd, cwd=PROJECT, env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=180)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            events = [json.loads(line) for line in proc.stdout.splitlines()]   # JSON lines only
            kinds = [e["event"] for e in events]
            self.assertEqual(kinds[0], "phase")
            self.assertEqual(kinds[-1], "done")
            self.assertEqual([e["done"] for e in events if e["event"] == "progress"], [1, 2, 3, 4])
            self.assertIn("health", [e.get("phase") for e in events if e["event"] == "phase"])
            done = events[-1]
            self.assertEqual((done["command"], done["exit"]), ("health", 0))
            self.assertEqual(done["result"], os.path.join(out_dir, "health.json"))
            self.assertEqual(done["summary"]["ok"], 1)
            self.assertEqual(done["summary"]["damaged"], 3)
            self.assertEqual(done["summary"]["skipped"], 1)
            with open(done["result"], encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertTrue(doc["complete"])
            status = {v["relpath"]: v["status"] for v in doc["videos"]}
            self.assertEqual(status, {"Cut (2020)/Cut (2020).mkv": "damaged",
                                      "Garbled (2020)/Garbled (2020).mkv": "damaged",
                                      "Good (2020)/Good (2020).mkv": "ok",
                                      "Noise (2020)/Noise (2020).mkv": "damaged"})
            for video in doc["videos"]:
                for key in ("relpath", "ok", "problems", "checked_windows", "seconds"):
                    self.assertIn(key, video)
            self.assertIn("look damaged", proc.stderr)    # human text went to stderr

    def test_cli_report_dir_writes_next_to_plan(self):
        with tempfile.TemporaryDirectory(prefix="plexfixer-health-report-") as report:
            plan = {"root": self.lib, "created_at": "2026-11-26T20:00:00", "operations": [],
                    "scan": {"root": self.lib, "units": [
                        {"id": "Good (2020)/Good (2020).mkv",
                         "videos": [{"relpath": "Good (2020)/Good (2020).mkv"}]},
                        {"id": "Cut (2020)/Cut (2020).mkv",
                         "videos": [{"relpath": "Cut (2020)/Cut (2020).mkv"}]},
                        {"id": "Noise (2020)/Noise (2020).mkv",
                         "videos": [{"relpath": "Noise (2020)/Noise (2020).mkv"}]}]}}
            with open(os.path.join(report, "plan.json"), "w", encoding="utf-8") as fh:
                json.dump(plan, fh)
            out, err = io.StringIO(), io.StringIO()
            code = health.main(["check", report, "--limit", "2", "--ffmpeg", FFMPEG], stdout=out, stderr=err)
            self.assertEqual(code, 0, err.getvalue())
            with open(os.path.join(report, "health.json"), encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual([v["relpath"] for v in doc["videos"]],
                             ["Good (2020)/Good (2020).mkv", "Cut (2020)/Cut (2020).mkv"])
            self.assertEqual(doc["summary"]["total"], 2)
            self.assertIn("Results:", out.getvalue())
            self.assertEqual(sorted(os.listdir(report)), ["health.json", "plan.json"])

    def test_cli_usage_problems(self):
        with tempfile.TemporaryDirectory(prefix="plexfixer-health-usage-") as tmp:
            cases = [
                (["check", self.lib, "--ffmpeg", FFMPEG], 2),                                  # no --out
                (["check", self.lib, "--out", os.path.join(self.lib, "Good (2020)"),
                  "--ffmpeg", FFMPEG], 2),                                                     # inside library
                (["check", os.path.join(tmp, "nope"), "--out", tmp], 2),
                (["check", self.lib, "--out", tmp, "--ffmpeg", os.path.join(tmp, "no-ffmpeg")], 3),
                (["check", self.lib, "--workers", "0", "--out", tmp], 2),
                (["frobnicate"], 2),
            ]
            for argv, expected in cases:
                with self.subTest(argv=argv):
                    out, err = io.StringIO(), io.StringIO()
                    code = health.main(argv + ["--json-progress"] if argv[0] == "check" else argv,
                                       stdout=out, stderr=err)
                    self.assertEqual(code, expected, err.getvalue())
                    if argv[0] == "check":
                        event = json.loads(out.getvalue().splitlines()[-1])
                        self.assertEqual((event["event"], event["exit"]), ("error", expected))
            self.assertEqual(os.listdir(tmp), [])          # nothing written on errors
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Good (2020)", "health.json")))


if __name__ == "__main__":
    unittest.main()
