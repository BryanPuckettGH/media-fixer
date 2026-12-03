"""Tests for the Mac app bridge (docs/MAC-APP-GUIDE.md): --home / PLEXFIXER_HOME,
--json-progress events, the new scan options, apply --exclude and `history`.

Everything happens in temporary folders with fake video bytes; scans use --no-probe
or a fake probe_many, and the online lookups are fakes (never the network).
"""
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
import types
import unittest
from unittest import mock

from plexfixer import apply as apply_mod
from plexfixer import cli
from plexfixer import tidy as tidy_mod
from plexfixer.models import ProbeInfo, Settings
from tests.test_apply import build_library, make_plan
from tests.test_cli import make_library

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVENT_KINDS = {"phase", "progress", "log", "done", "error"}
PHASES = {"scan", "probe", "identify", "online", "plan", "report", "apply", "tidy", "undo"}


def run_main(argv):
    """cli.main in-process: (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class JsonCase(unittest.TestCase):
    """Helpers for --json-progress runs."""

    def run_json(self, argv):
        """Run with --json-progress: (exit code, events, stderr). Checks the stream shape."""
        code, out, err = run_main(list(argv) + ["--json-progress"])
        events = []
        for line in out.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                self.fail("stdout has a line that is not JSON: {!r}\nstderr: {}".format(line, err))
        self.assertTrue(events, "no events at all; stderr: " + err)
        for ev in events:
            self.assertIn(ev.get("event"), EVENT_KINDS, ev)
            if ev["event"] in ("phase", "progress"):
                self.assertIn(ev["phase"], PHASES, ev)
            if ev["event"] == "log":
                self.assertIn(ev["level"], ("info", "warning", "error"), ev)
                self.assertIsInstance(ev["message"], str)
            if ev["event"] == "progress":
                self.assertIsInstance(ev["done"], int)
        final = [ev for ev in events if ev["event"] in ("done", "error")]
        self.assertEqual(len(final), 1, "exactly one done/error event: {}".format(final))
        self.assertIs(events[-1], final[0], "the done/error event comes last")
        self.assertEqual(final[0]["exit"], code)
        self.assertNotIn("Traceback", out)
        return code, events, err


# ---------------------------------------------------------------------------
# --home / PLEXFIXER_HOME
# ---------------------------------------------------------------------------

class HomeTests(JsonCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="plexfixer-bridge-")
        self.base = os.path.realpath(self._tmp.name)
        self.lib = os.path.join(self.base, "Movies")
        os.makedirs(self.lib)
        make_library(self.lib)
        self.home = os.path.join(self.base, "App Support", "Plex Fixer")
        os.makedirs(self.home)

    def tearDown(self):
        self._tmp.cleanup()

    def env(self, **extra):
        """The environment for a home-folder run: the test package's config / fixes
        overrides removed, so the home folder's files are the ones used."""
        patch = mock.patch.dict(os.environ, extra)
        patch.start()
        self.addCleanup(patch.stop)
        for name in (cli.CONFIG_DIR_ENV, "PLEXFIXER_FIXES", cli.CACHE_ENV):
            os.environ.pop(name, None)

    def reports(self):
        folder = os.path.join(self.home, "reports")
        return sorted(d for d in os.listdir(folder) if not d.startswith(".")) \
            if os.path.isdir(folder) else []

    def test_resolve_home(self):
        self.assertIsNone(cli.resolve_home(None, environ={}))
        self.assertIsNone(cli.resolve_home(None, environ={cli.HOME_ENV: "  "}))
        self.assertEqual(cli.resolve_home(None, environ={cli.HOME_ENV: self.home}), self.home)
        other = os.path.join(self.base, "other")
        self.assertEqual(cli.resolve_home(other, environ={cli.HOME_ENV: self.home}), other)
        with self.assertRaises(cli.UsageError):
            cli.resolve_home("  ", environ={})
        a_file = os.path.join(self.base, "file.txt")
        open(a_file, "w").close()
        with self.assertRaises(cli.UsageError):
            cli.resolve_home(a_file, environ={})
        self.assertEqual(cli.reports_dir_for(self.home), os.path.join(self.home, "reports"))
        self.assertEqual(cli.reports_dir_for(None), cli.default_reports_dir())

    def test_env_home_holds_reports_cache_config_and_fixes(self):
        self.env(**{cli.HOME_ENV: self.home})
        with open(os.path.join(self.home, "config.local.json"), "w") as fh:
            json.dump({"four_k": "keep-both"}, fh)
        with open(os.path.join(self.home, "fixes.json"), "w") as fh:
            json.dump({"leave_alone": [{"path": "Alien (1979)/Alien (1979).mp4",
                                        "why": "checked by hand"}]}, fh)

        def fake_probe_many(jobs, ffprobe, workers=8, timeout_s=60, cache=None, progress=None):
            seen["cache"] = cache.path
            return {path: ProbeInfo(ok=True, width=1920, height=800, tier=1080,
                                    tier_label="1080p", duration_s=5700.0)
                    for path, _size, _mtime in jobs}
        seen = {}
        with mock.patch.object(cli.probe_mod, "find_ffprobe", return_value="/fake/ffprobe"), \
                mock.patch.object(cli.probe_mod, "probe_many", side_effect=fake_probe_many):
            code, out, err = run_main(["scan", self.lib, "--no-open"])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.reports()), 1)
        report = os.path.join(self.home, "reports", self.reports()[0])
        self.assertIn(report, out)
        self.assertEqual(seen["cache"], os.path.join(self.home, "reports", ".cache",
                                                     "probe_cache.json"))
        with open(os.path.join(report, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertTrue(plan["settings"]["keep_1080p_with_4k"])      # four_k from home
        self.assertEqual(plan["summary"]["fixes"]["file"], os.path.join(self.home, "fixes.json"))
        self.assertFalse(os.path.exists(os.path.join(PROJECT, "reports",
                                                     os.path.basename(report))))

    def test_home_option_before_or_after_the_command(self):
        self.env()
        for argv in (["--home", self.home, "scan", self.lib, "--no-probe", "--no-open"],
                     ["scan", self.lib, "--no-probe", "--no-open", "--home", self.home]):
            with self.subTest(argv=argv):
                before = len(self.reports())
                code, out, err = run_main(argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(len(self.reports()), before + 1)

    def test_home_option_beats_the_environment_and_out_still_wins(self):
        other = os.path.join(self.base, "other home")
        self.env(**{cli.HOME_ENV: other})
        code, _out, err = run_main(["scan", self.lib, "--no-probe", "--no-open",
                                    "--home", self.home])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.reports()), 1)
        self.assertFalse(os.path.exists(other))
        out_dir = os.path.join(self.base, "chosen")
        code, _out, err = run_main(["scan", self.lib, "--no-probe", "--no-open", "--out", out_dir])
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "plan.json")))

    def test_api_keys_come_from_the_home_folder(self):
        self.env(**{cli.HOME_ENV: self.home})
        empty = {"tmdb_api_key": None, "tmdb_read_token": None, "fanart_api_key": None}
        with mock.patch("plexfixer.online.load_config", return_value=empty) as load:
            code, _out, err = run_main(["scan", self.lib, "--no-probe", "--no-open", "--online",
                                        "--online-source", "tmdb"])
        self.assertEqual(code, 0, err)
        self.assertEqual(load.call_args[0][0], self.home)
        self.assertIn(self.home, err)          # where to put the keys

    def test_home_inside_the_library_is_refused(self):
        inside = os.path.join(self.lib, "home")
        self.env()
        code, events, _err = self.run_json(["scan", self.lib, "--no-probe", "--no-open",
                                            "--home", inside])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertEqual(events[-1]["event"], "error")
        self.assertIn("inside the movie folder", events[-1]["message"])
        self.assertFalse(os.path.exists(inside))

    def test_home_that_is_a_file_is_refused(self):
        a_file = os.path.join(self.base, "file.txt")
        open(a_file, "w").close()
        self.env()
        code, _out, err = run_main(["scan", self.lib, "--no-probe", "--home", a_file])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("is a file", err)


# ---------------------------------------------------------------------------
# --json-progress for scan
# ---------------------------------------------------------------------------

class ScanEventTests(JsonCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="plexfixer-bridge-")
        self.base = os.path.realpath(self._tmp.name)
        self.lib = os.path.join(self.base, "Movies")
        os.makedirs(self.lib)
        make_library(self.lib)
        self.out = os.path.join(self.base, "report")
        self.cache = os.path.join(self.base, "cache")

    def tearDown(self):
        self._tmp.cleanup()

    def scan_args(self, *extra):
        return ["scan", self.lib, "--out", self.out, "--cache-dir", self.cache,
                "--no-open"] + list(extra)

    def test_scan_events(self):
        code, events, err = self.run_json(self.scan_args("--no-probe"))
        self.assertEqual(code, 0, err)
        phases = [ev["phase"] for ev in events if ev["event"] == "phase"]
        self.assertEqual(phases[0], "scan")
        for name in ("identify", "plan", "report"):
            self.assertIn(name, phases)
        done = events[-1]
        self.assertEqual((done["event"], done["command"], done["exit"]), ("done", "scan", 0))
        self.assertEqual(done["report_dir"], self.out)
        self.assertEqual(done["plan"], os.path.join(self.out, "plan.json"))
        self.assertEqual(done["report"], os.path.join(self.out, "report.html"))
        self.assertTrue(os.path.isfile(done["plan"]))
        self.assertEqual(done["summary"]["units"], 3)
        self.assertIn("Nothing in your movie folder was changed", err)     # human text: stderr
        self.assertIn("Report:", err)

    def test_probe_progress_is_throttled_and_ends_at_the_total(self):
        def fake_probe_many(jobs, ffprobe, workers=8, timeout_s=60, cache=None, progress=None):
            for _ in range(2):
                for i in range(1, 1001):            # 1,000 updates in a few milliseconds
                    progress(i, 1000)
            return {path: ProbeInfo(ok=True, width=1920, height=800, tier=1080,
                                    tier_label="1080p", duration_s=5700.0)
                    for path, _size, _mtime in jobs}

        with mock.patch.object(cli.probe_mod, "find_ffprobe", return_value="/fake/ffprobe"), \
                mock.patch.object(cli.probe_mod, "probe_many", side_effect=fake_probe_many):
            code, events, err = self.run_json(self.scan_args())
        self.assertEqual(code, 0, err)
        probe = [ev for ev in events if ev["event"] == "progress" and ev["phase"] == "probe"]
        self.assertTrue(probe)
        self.assertLess(len(probe), 20, "progress events must be throttled")
        self.assertEqual((probe[-1]["done"], probe[-1]["total"]), (1000, 1000))
        self.assertEqual(probe[-1]["message"], "Checking video files")
        self.assertIn("probe", [ev["phase"] for ev in events if ev["event"] == "phase"])

    def test_stray_prints_go_to_stderr(self):
        real = cli.report_mod.write_report

        def noisy(plan, out_dir):
            print("noise from some module")
            return real(plan, out_dir)

        with mock.patch.object(cli.report_mod, "write_report", side_effect=noisy):
            code, events, err = self.run_json(self.scan_args("--no-probe"))
        self.assertEqual(code, 0, err)
        self.assertIn("noise from some module", err)

    def test_missing_library_is_an_error_event(self):
        code, events, _err = self.run_json(["scan", os.path.join(self.base, "nope"),
                                            "--no-probe"])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertEqual((events[-1]["event"], events[-1]["command"]), ("error", "scan"))
        self.assertIn("not found", events[-1]["message"])

    def test_missing_ffprobe_is_exit_3(self):
        with mock.patch.object(cli.probe_mod, "find_ffprobe", return_value=None):
            code, events, _err = self.run_json(self.scan_args())
        self.assertEqual(code, cli.EXIT_NO_FFPROBE)
        self.assertEqual(events[-1]["event"], "error")
        self.assertIn("ffprobe", events[-1]["message"])

    def test_unexpected_error_is_exit_1_without_a_traceback(self):
        with mock.patch.object(cli.decide_mod, "decide", side_effect=RuntimeError("boom")):
            code, events, err = self.run_json(self.scan_args("--no-probe"))
        self.assertEqual(code, cli.EXIT_ERROR)
        self.assertEqual(events[-1]["event"], "error")
        self.assertIn("boom", events[-1]["message"])
        self.assertNotIn("Traceback", err)
        self.assertFalse(os.path.exists(self.out))

    def test_ctrl_c_is_exit_130(self):
        with mock.patch.object(cli.scan_mod, "scan_library", side_effect=KeyboardInterrupt):
            code, events, _err = self.run_json(self.scan_args("--no-probe"))
        self.assertEqual(code, cli.EXIT_INTERRUPTED)
        self.assertEqual((events[-1]["event"], events[-1]["exit"]), ("error", 130))

    def test_bad_option_is_an_error_event(self):
        for argv in (["scan", self.lib, "--keep", "best"], ["scan", self.lib, "--collection-min", "0"],
                     ["scan", self.lib, "--id-tag", "tvdb"], ["frobnicate"]):
            with self.subTest(argv=argv):
                code, events, err = self.run_json(argv)
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertEqual(events[-1]["event"], "error")
                self.assertTrue(events[-1]["message"])
                self.assertIn("Problem", err)

    def test_warnings_become_log_events(self):
        empty = {"tmdb_api_key": None, "tmdb_read_token": None, "fanart_api_key": None}
        with mock.patch("plexfixer.online.load_config", return_value=empty):
            code, events, err = self.run_json(self.scan_args("--no-probe", "--online",
                                                             "--online-source", "tmdb"))
        self.assertEqual(code, 0, err)
        warnings = [ev["message"] for ev in events
                    if ev["event"] == "log" and ev["level"] == "warning"]
        self.assertTrue(any("TMDB key is missing" in w for w in warnings), warnings)

    def test_events_stop_quietly_when_the_reader_goes_away(self):
        class Closed(io.StringIO):
            def write(self, text):
                raise BrokenPipeError(32, "Broken pipe")

        emitter = cli.JsonEvents(Closed())
        emitter.phase("scan", "x")
        emitter.progress("scan", 1, 2)
        emitter.done("scan", 0)
        self.assertTrue(emitter.broken)

    def test_progress_throttle_with_a_clock(self):
        stream = io.StringIO()
        now = [100.0]
        emitter = cli.JsonEvents(stream, clock=lambda: now[0])
        emitter.progress("probe", 1, 10)          # first: shown
        emitter.progress("probe", 2, 10)          # too soon: dropped
        now[0] += 0.11
        emitter.progress("probe", 3, 10)          # shown
        emitter.progress("probe", 10, 10)         # the last one is always shown
        emitter.progress("probe", 10, 10)
        emitter.done("scan", 0, report_dir="/x", event="not allowed", exit=5)
        emitter.error("scan", 1, "second terminal event is dropped")
        lines = [json.loads(l) for l in stream.getvalue().splitlines()]
        self.assertEqual([l.get("done") for l in lines[:-1]], [1, 3, 10, 10])
        self.assertEqual(lines[-1], {"event": "done", "command": "scan", "exit": 0,
                                     "report_dir": "/x"})

    def test_subprocess_stdout_is_json_only(self):
        env = dict(os.environ)
        env.pop("PLEXFIXER_DEBUG", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PLEXFIXER_HOME"] = os.path.join(self.base, "home")
        result = subprocess.run([sys.executable, "-B", "-m", "plexfixer", "scan", self.lib,
                                 "--no-probe", "--no-open", "--json-progress"],
                                cwd=PROJECT, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(events[-1]["event"], "done")
        self.assertTrue(events[-1]["report_dir"].startswith(os.path.join(self.base, "home",
                                                                         "reports")))
        self.assertIn("scanning", result.stderr)


# ---------------------------------------------------------------------------
# New scan options -> Settings
# ---------------------------------------------------------------------------

class ScanOptionTests(unittest.TestCase):
    def parse(self, *extra):
        return cli.make_settings(cli.build_parser().parse_args(["scan", "/x"] + list(extra)))

    def test_defaults_are_todays_behaviour(self):
        settings, defaults = self.parse(), Settings()
        for name in ("keep_policy", "quality_tags", "id_tag", "use_collections",
                     "collection_min_movies", "online_source", "min_tier", "workers"):
            self.assertEqual(getattr(settings, name), getattr(defaults, name), name)

    def test_every_option(self):
        settings = self.parse("--keep", "lowest", "--no-quality-tags", "--id-tag", "imdb",
                              "--no-collections", "--collection-min", "3",
                              "--online-source", "free")
        self.assertEqual(settings.keep_policy, "lowest")
        self.assertFalse(settings.quality_tags)
        self.assertEqual(settings.id_tag, "imdb")
        self.assertFalse(settings.use_collections)
        self.assertEqual(settings.collection_min_movies, 3)
        self.assertEqual(settings.online_source, "free")
        self.assertEqual(self.parse("--keep", "smallest").keep_policy, "smallest")
        self.assertEqual(self.parse("--id-tag", "tmdb").id_tag, "tmdb")
        # --keep does not get in the way of the older --keep-1080p-with-4k
        both = self.parse("--keep", "highest", "--keep-1080p-with-4k")
        self.assertTrue(both.keep_1080p_with_4k)

    def test_options_reach_plan_json(self):
        with tempfile.TemporaryDirectory(prefix="plexfixer-bridge-") as tmp:
            lib = os.path.join(tmp, "Movies")
            os.makedirs(lib)
            make_library(lib)
            out = os.path.join(tmp, "report")
            code, _out, err = run_main(["scan", lib, "--out", out, "--cache-dir",
                                        os.path.join(tmp, "c"), "--no-probe", "--no-open",
                                        "--keep", "smallest", "--id-tag", "tmdb",
                                        "--no-quality-tags", "--no-collections",
                                        "--collection-min", "4"])
            self.assertEqual(code, 0, err)
            with open(os.path.join(out, "plan.json"), encoding="utf-8") as fh:
                saved = json.load(fh)["settings"]
        self.assertEqual((saved["keep_policy"], saved["id_tag"], saved["quality_tags"],
                          saved["use_collections"], saved["collection_min_movies"]),
                         ("smallest", "tmdb", False, False, 4))

    def test_help_lists_the_new_options(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["scan", "--help"])
        for option in ("--keep ", "--no-quality-tags", "--id-tag", "--no-collections",
                       "--collection-min", "--online-source", "--home", "--json-progress"):
            self.assertIn(option, out.getvalue())


# ---------------------------------------------------------------------------
# --online-source
# ---------------------------------------------------------------------------

class FakeLookup:
    """Stands in for online.Lookup / keyless.KeylessLookup (never the network)."""

    instances = []

    def __init__(self, http_get=None, cache_dir=None):
        self.cache_dir = cache_dir
        self.asked = []
        self.errors = []
        self.disabled_reason = None
        self.fanart_disabled_reason = None
        FakeLookup.instances.append(self)

    def identify(self, parsed, duration_s=None):
        self.asked.append(parsed.title)
        return None


class OnlineSourceTests(JsonCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="plexfixer-bridge-")
        self.base = os.path.realpath(self._tmp.name)
        self.lib = os.path.join(self.base, "Movies")
        os.makedirs(self.lib)
        make_library(self.lib)
        self.out = os.path.join(self.base, "report")
        self.cache = os.path.join(self.base, "cache")
        FakeLookup.instances = []
        fake = types.ModuleType("plexfixer.keyless")
        fake.KeylessLookup = FakeLookup
        patch = mock.patch.dict(sys.modules, {"plexfixer.keyless": fake})
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def scan(self, *extra, keys=None):
        config = keys or {"tmdb_api_key": None, "tmdb_read_token": None, "fanart_api_key": None}
        tmdb = FakeLookup.__new__(FakeLookup)
        FakeLookup.__init__(tmdb)
        FakeLookup.instances.remove(tmdb)
        with mock.patch("plexfixer.online.load_config", return_value=config), \
                mock.patch("plexfixer.online.build_lookup", return_value=tmdb) as built:
            code, out, err = run_main(["scan", self.lib, "--out", self.out, "--cache-dir",
                                       self.cache, "--no-probe", "--no-open", "--online"]
                                      + list(extra))
        self.assertEqual(code, 0, err)
        with open(os.path.join(self.out, "plan.json"), encoding="utf-8") as fh:
            summary = json.load(fh)["summary"]
        shutil.rmtree(self.out)
        return summary, built, tmdb, err

    def test_free_uses_the_keyless_lookup(self):
        summary, built, _tmdb, _err = self.scan("--online-source", "free")
        self.assertEqual(len(FakeLookup.instances), 1)
        self.assertTrue(FakeLookup.instances[0].asked)
        self.assertEqual(FakeLookup.instances[0].cache_dir, self.cache)
        built.assert_not_called()
        self.assertEqual((summary["online"], summary["online_source"]), (True, "free"))

    def test_auto_without_keys_uses_the_free_lookup(self):
        summary, built, _tmdb, err = self.scan()
        self.assertEqual(len(FakeLookup.instances), 1)
        built.assert_not_called()
        self.assertEqual(summary["online_source"], "free")
        self.assertIn("free online lookup", err)

    def test_auto_with_keys_uses_tmdb(self):
        keys = {"tmdb_api_key": "k", "tmdb_read_token": None, "fanart_api_key": "f"}
        summary, built, tmdb, _err = self.scan(keys=keys)
        built.assert_called_once()
        self.assertTrue(tmdb.asked)
        self.assertEqual(FakeLookup.instances, [])
        self.assertEqual(summary["online_source"], "tmdb")

    def test_tmdb_without_keys_stays_off(self):
        summary, built, _tmdb, err = self.scan("--online-source", "tmdb")
        self.assertEqual(FakeLookup.instances, [])
        self.assertFalse(summary["online"])
        self.assertIn("TMDB key is missing", err)

    def test_missing_free_lookup_is_a_friendly_note(self):
        with mock.patch.dict(sys.modules, {"plexfixer.keyless": None}):
            summary, _built, _tmdb, err = self.scan("--online-source", "free")
            self.assertFalse(summary["online"])
            self.assertIn("free online lookup is not part of this copy", err)
            # auto without keys and without the free lookup: the old TMDB help
            summary, _built, _tmdb, err = self.scan()
            self.assertFalse(summary["online"])
            self.assertIn("TMDB key is missing", err)

    def test_online_progress_events(self):
        code, events, err = self.run_json(["scan", self.lib, "--out", self.out, "--cache-dir",
                                           self.cache, "--no-probe", "--no-open", "--online",
                                           "--online-source", "free"])
        self.assertEqual(code, 0, err)
        online = [ev for ev in events if ev["event"] == "progress" and ev["phase"] == "online"]
        self.assertTrue(online)
        self.assertEqual(online[-1]["done"], online[-1]["total"])
        self.assertIn("online", [ev["phase"] for ev in events if ev["event"] == "phase"])


# ---------------------------------------------------------------------------
# apply / undo / tidy with --json-progress, apply --exclude, history
# ---------------------------------------------------------------------------

class ApplyBridgeBase(JsonCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="plexfixer-bridge-"))
        self.lib = build_library(self.tmp)
        self.report = os.path.join(self.tmp, "report")
        self.holding = make_plan(self.lib, self.report)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def exclude_file(self, data):
        path = os.path.join(self.tmp, "exclude.json")
        with open(path, "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)
        return path

    def lib_has(self, rel):
        return os.path.lexists(os.path.join(self.lib, *rel.split("/")))


DUP = "Kung Fu Panda 3 (2016) 720p"
DUP_ID = "Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p.mp4"
SAMPLE = "Alien (1979) 1080p/Alien (1979) 1080p-sample.mkv"
JUNK = "Alien (1979) 1080p/www.YTS.MX.jpg"
JUNK2 = "Alien (1979) 1080p/YTSProxies.com.txt"
AUTO_ITEMS = 4                 # DUP, SAMPLE, JUNK and JUNK2 go to the holding folder


class ApplyEventTests(ApplyBridgeBase):
    def test_preview_lists_the_items_and_moves_nothing(self):
        code, events, err = self.run_json(["apply", self.report])
        self.assertEqual(code, 0, err)
        done = events[-1]
        self.assertEqual((done["event"], done["command"], done["preview"]), ("done", "apply", True))
        self.assertEqual(done["report_dir"], self.report)
        self.assertIsNone(done["run_dir"])
        items = {item["src"]: item for item in done["preview_items"]}
        for src in (DUP, SAMPLE, JUNK, JUNK2):
            self.assertIn(src, items)
        self.assertEqual(len(items), AUTO_ITEMS)
        for item in done["preview_items"]:
            for key in ("src", "dst", "reason", "category", "size_bytes"):
                self.assertIn(key, item)
        self.assertEqual(items[DUP]["category"], "duplicate")
        self.assertGreater(items[DUP]["size_bytes"], 0)
        self.assertEqual(done["preview_total"], len(done["preview_items"]))
        self.assertTrue(self.lib_has(DUP) and self.lib_has(SAMPLE))
        self.assertFalse(os.path.exists(self.holding))
        self.assertIn("This was a dry run", err)
        self.assertIn("apply", [ev["phase"] for ev in events if ev["event"] == "phase"])

    def test_yes_moves_and_reports_the_run(self):
        code, events, err = self.run_json(["apply", self.report, "--yes"])
        self.assertEqual(code, 0, err)
        done = events[-1]
        self.assertEqual((done["event"], done["preview"]), ("done", False))
        self.assertTrue(os.path.isdir(done["run_dir"]))
        self.assertEqual(os.path.dirname(done["run_dir"]), self.holding)
        self.assertEqual(done["journal"], os.path.join(done["run_dir"], apply_mod.JOURNAL_NAME))
        self.assertEqual(done["result"], os.path.join(done["run_dir"], apply_mod.RESULT_NAME))
        self.assertTrue(os.path.isfile(done["result"]))
        self.assertEqual(done["report_result"], os.path.join(self.report, apply_mod.RESULT_NAME))
        self.assertEqual(done["summary"]["moved"], AUTO_ITEMS)
        self.assertFalse(self.lib_has(DUP) or self.lib_has(SAMPLE) or self.lib_has(JUNK))
        progress = [ev for ev in events if ev["event"] == "progress"]
        self.assertTrue(progress)
        self.assertEqual(progress[-1]["done"], progress[-1]["total"])
        self.assertTrue(any("Moved 4 items" in ev["message"] for ev in events
                            if ev["event"] == "log"))

    def test_exclude_leaves_items_alone_and_lists_them(self):
        path = self.exclude_file([DUP_ID, SAMPLE])
        code, events, err = self.run_json(["apply", self.report, "--yes", "--exclude", path])
        self.assertEqual(code, 0, err)
        done = events[-1]
        self.assertTrue(self.lib_has(DUP) and self.lib_has(SAMPLE))
        self.assertFalse(self.lib_has(JUNK) or self.lib_has(JUNK2))
        self.assertEqual(done["summary"]["moved"], AUTO_ITEMS - 2)
        skipped = {item["src"]: item["reason"] for item in done["skipped_items"]}
        self.assertEqual(skipped.get(DUP), apply_mod.EXCLUDED_REASON)
        self.assertEqual(skipped.get(SAMPLE), apply_mod.EXCLUDED_REASON)
        self.assertEqual(done["summary"]["excluded"], 2)
        with open(done["result"], encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertIn(DUP, [s["relpath"] for s in result["skipped"]])

    def test_exclude_by_path_in_a_plain_run(self):
        path = self.exclude_file({DUP: "keep the 720p copy"})
        lines = []
        code = apply_mod.apply_plan(self.report, yes=False, exclude=path, out=lines.append)
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertIn(apply_mod.EXCLUDED_REASON, text)
        self.assertIn(DUP, text)

    def test_select_ops_with_exclude(self):
        _path, plan = apply_mod.load_plan(self.report)
        everything = apply_mod.select_ops(plan)
        fewer = apply_mod.select_ops(plan, exclude={JUNK})
        self.assertEqual(len(fewer), len(everything) - 1)
        self.assertNotIn(JUNK, [op["src"] for op in fewer])
        self.assertEqual(apply_mod.select_ops(plan, exclude=set()), everything)

    def test_bad_exclude_files(self):
        for data in ("{not json", [1, 2], "\"just text\""):
            with self.subTest(data=data):
                path = self.exclude_file(data)
                code, events, _err = self.run_json(["apply", self.report, "--exclude", path])
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertEqual(events[-1]["event"], "error")
                self.assertIn("leave alone", events[-1]["message"])
        code, events, _err = self.run_json(["apply", self.report, "--exclude",
                                            os.path.join(self.tmp, "missing.json")])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertFalse(os.path.exists(self.holding))

    def test_missing_report_is_exit_2(self):
        code, events, _err = self.run_json(["apply", os.path.join(self.tmp, "nope")])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertEqual((events[-1]["event"], events[-1]["command"]), ("error", "apply"))
        self.assertIn("plan.json", events[-1]["message"])

    def _interrupt_after_first_move(self, signum):
        real = os.rename
        calls = []

        def rename(src, dst):
            real(src, dst)
            calls.append(src)
            if len(calls) == 1 and signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
                signal.raise_signal(signum)    # the moves' stop flag is listening
        with mock.patch("plexfixer.tidy._EXCL", False), mock.patch.object(apply_mod.os, "rename", side_effect=rename):
            return self.run_json(["apply", self.report, "--yes"])

    @unittest.skipUnless(hasattr(signal, "raise_signal"), "needs Python 3.8+")
    def test_ctrl_c_during_the_moves_is_exit_130_with_the_run(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signum):
                code, events, _err = self._interrupt_after_first_move(signum)
                self.assertEqual(code, cli.EXIT_INTERRUPTED)
                final = events[-1]
                self.assertEqual((final["event"], final["exit"]), ("error", 130))
                self.assertTrue(os.path.isfile(final["journal"]))
                self.assertEqual(final["summary"]["moved"], 1)
                code, events, err = self.run_json(["undo", final["run_dir"], "--yes"])
                self.assertEqual(code, 0, err)
                self.assertTrue(self.lib_has(DUP) and self.lib_has(SAMPLE)
                                and self.lib_has(JUNK))
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)


class UndoAndHistoryTests(ApplyBridgeBase):
    def apply_yes(self):
        code, events, err = self.run_json(["apply", self.report, "--yes"])
        self.assertEqual(code, 0, err)
        return events[-1]["run_dir"]

    def history(self, *extra):
        code, out, err = run_main(["history", self.lib, "--json"] + list(extra))
        self.assertEqual(code, 0, err)
        runs = json.loads(out)
        self.assertIsInstance(runs, list)
        return runs

    def test_undo_preview_and_yes(self):
        run_dir = self.apply_yes()
        code, events, err = self.run_json(["undo", run_dir])
        self.assertEqual(code, 0, err)
        done = events[-1]
        self.assertEqual((done["command"], done["preview"]), ("undo", True))
        self.assertEqual(done["run_dir"], run_dir)
        back = {item["dst"]: item for item in done["preview_items"]}
        self.assertEqual(back[DUP]["action"], "put_back")
        self.assertEqual(back[DUP]["src"], DUP)
        self.assertFalse(self.lib_has(DUP))
        code, events, err = self.run_json(["undo", run_dir, "--yes"])
        self.assertEqual(code, 0, err)
        done = events[-1]
        self.assertEqual((done["event"], done["preview"]), ("done", False))
        self.assertEqual(done["summary"]["restored"], AUTO_ITEMS)
        self.assertTrue(self.lib_has(DUP) and self.lib_has(SAMPLE) and self.lib_has(JUNK))

    def test_history_of_cleanup_and_tidy_runs(self):
        self.assertEqual(self.history(), [])          # no holding folder yet
        cleanup = self.apply_yes()
        runs = self.history()
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual((run["kind"], run["run_dir"], run["undone"], run["items"]),
                         ("cleanup", cleanup, False, AUTO_ITEMS))
        self.assertEqual(run["journal"], os.path.join(cleanup, apply_mod.JOURNAL_NAME))
        self.assertGreater(run["bytes"], 0)
        self.assertTrue(run["created_at"])
        # tidy after a fresh scan
        make_plan(self.lib, self.report)
        code, events, err = self.run_json(["tidy", self.report, "--yes"])
        self.assertEqual(code, 0, err)
        tidy_run = events[-1]["run_dir"]
        self.assertEqual(events[-1]["result"], os.path.join(tidy_run, tidy_mod.TIDY_RESULT))
        self.assertEqual(events[-1]["journal"], os.path.join(tidy_run, tidy_mod.TIDY_JOURNAL))
        kinds = {r["kind"]: r for r in self.history()}
        self.assertEqual(set(kinds), {"cleanup", "tidy"})
        self.assertGreater(kinds["tidy"]["items"], 0)
        self.assertFalse(kinds["tidy"]["undone"])
        # undo both: history says so
        for run_dir in (tidy_run, cleanup):
            code, events, err = self.run_json(["undo", run_dir, "--yes"])
            self.assertEqual(code, 0, err)
        kinds = {r["kind"]: r for r in self.history()}
        self.assertTrue(kinds["tidy"]["undone"])
        self.assertTrue(kinds["cleanup"]["undone"])
        self.assertEqual(kinds["cleanup"]["undone_items"], AUTO_ITEMS)

    def test_history_is_newest_first_and_only_this_library(self):
        os.makedirs(self.holding)

        def fake_run(name, journal, header, records=()):
            folder = os.path.join(self.holding, name)
            os.makedirs(folder)
            with open(os.path.join(folder, journal), "w", encoding="utf-8") as fh:
                for rec in [dict(header, type="header")] + list(records):
                    fh.write(json.dumps(rec) + "\n")
            return folder

        moved = {"i": 1, "rel": "A/a.mkv", "hold_rel": "A/a.mkv", "size": 10, "kind": "file",
                 "category": "junk"}
        old = fake_run("2026-11-01_10-00-00 cleanup", apply_mod.JOURNAL_NAME,
                       {"library": self.lib, "created_at": "2026-11-01T10:00:00"},
                       [dict(moved, type="intent"), dict(moved, type="move"),
                        {"type": "undone", "i": 1}])
        new = fake_run("2026-11-03_10-00-00 cleanup", apply_mod.JOURNAL_NAME,
                       {"library": self.lib, "created_at": "2026-11-03T10:00:00"},
                       [dict(moved, type="intent"), dict(moved, type="move")])
        tv = fake_run("2026-11-02_10-00-00 tv", cli.TV_JOURNAL_NAME,
                      {"library": os.path.join(os.path.dirname(self.lib), "Movies"),
                       "created_at": "2026-11-02T10:00:00-05:00"},
                      [{"type": "intent", "i": 1, "op": "to_holding", "size": 7},
                       {"type": "move", "i": 1}, {"type": "intent", "i": 2, "op": "mkdir"},
                       {"type": "done", "i": 2}])
        fake_run("2026-11-04_10-00-00 cleanup", apply_mod.JOURNAL_NAME,
                 {"library": "/Volumes/Other/TV Shows", "created_at": "2026-11-04T10:00:00"},
                 [dict(moved, type="intent"), dict(moved, type="move")])
        broken = os.path.join(self.holding, "2026-10-01_09-00-00 tidy")
        os.makedirs(broken)
        with open(os.path.join(broken, tidy_mod.TIDY_JOURNAL), "w") as fh:
            fh.write("not json\n")
        os.makedirs(os.path.join(self.holding, "not a run"))
        runs = self.history()
        self.assertEqual([r["run_dir"] for r in runs], [new, tv, old, broken])
        self.assertEqual([r["kind"] for r in runs], ["cleanup", "tv", "cleanup", "tidy"])
        self.assertEqual([r["undone"] for r in runs], [False, False, True, False])
        self.assertEqual((runs[1]["items"], runs[1]["bytes"]), (1, 7))
        self.assertIn("problem", runs[3])
        self.assertEqual(runs[3]["created_at"], "2026-10-01T09:00:00")
        for run in runs:
            for key in ("run_dir", "kind", "created_at", "items", "bytes", "undone", "journal"):
                self.assertIn(key, run)
        # the plain list and the --json-progress event
        code, out, err = run_main(["history", self.lib])
        self.assertEqual(code, 0, err)
        self.assertIn("2026-11-03 10:00", out)
        self.assertIn("put back", out)
        code, events, err = self.run_json(["history", self.lib])
        self.assertEqual(code, 0, err)
        self.assertEqual([r["run_dir"] for r in events[-1]["runs"]], [new, tv, old, broken])

    def test_history_of_a_missing_folder_is_exit_2(self):
        code, _out, err = run_main(["history", os.path.join(self.tmp, "nope"), "--json"])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("not found", err)

    def test_undo_of_a_tv_run_points_to_the_tv_command(self):
        folder = os.path.join(self.tmp, "2026-11-02_10-00-00 tv")
        os.makedirs(folder)
        open(os.path.join(folder, cli.TV_JOURNAL_NAME), "w").close()
        code, events, _err = self.run_json(["undo", folder])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("plexfixer.tv undo", events[-1]["message"])


class TidyEventTests(ApplyBridgeBase):
    def setUp(self):
        super().setUp()
        code, _events, err = self.run_json(["apply", self.report, "--yes"])
        self.assertEqual(code, 0, err)
        make_plan(self.lib, self.report)         # a fresh scan after the clean-up

    def test_tidy_preview_and_undo_preview(self):
        code, events, err = self.run_json(["tidy", self.report])
        self.assertEqual(code, 0, err)
        done = events[-1]
        self.assertEqual((done["command"], done["preview"]), ("tidy", True))
        renames = [item for item in done["preview_items"] if item["action"] == "rename"]
        self.assertTrue(renames)
        for item in renames:
            for key in ("src", "dst", "reason", "category", "size_bytes", "unit_id"):
                self.assertIn(key, item)
            self.assertTrue(self.lib_has(item["src"]))
        self.assertTrue(all(item["category"] in ("organize", "artwork", "cleanup")
                            for item in done["preview_items"]))
        code, events, err = self.run_json(["tidy", self.report, "--yes"])
        self.assertEqual(code, 0, err)
        run_dir = events[-1]["run_dir"]
        tidied = events[-1]["summary"]
        self.assertEqual(tidied["renamed"], len(renames))
        for item in renames:
            self.assertTrue(self.lib_has(item["dst"]), item)
        code, events, err = self.run_json(["undo", run_dir])
        self.assertEqual(code, 0, err)
        actions = {item["action"] for item in events[-1]["preview_items"]}
        self.assertIn("rename_back", actions)
        code, events, err = self.run_json(["undo", run_dir, "--yes"])
        self.assertEqual(code, 0, err)
        # every renamed file and every spare file that went to the holding folder comes back
        self.assertEqual(events[-1]["summary"]["renamed_back"],
                         tidied["renamed"] + tidied["parked"])
        for item in renames:
            self.assertTrue(self.lib_has(item["src"]), item)


# ---------------------------------------------------------------------------
# A movie folder at the top of a drive (audit H4): its holding folder is planned inside it
# ---------------------------------------------------------------------------

class DriveRootBridgeTests(ApplyBridgeBase):
    """apply and tidy refuse a holding folder inside the movie folder: an error event, and
    nothing is made. Runs made there anyway (plexfixer.tv allows that place) sit next to a
    .plexignore, which history and undo leave alone. (More in tests/test_plexignore.py.)"""

    def setUp(self):
        super().setUp()
        top, real = os.path.realpath(self.lib), os.path.ismount
        patcher = mock.patch("os.path.ismount",       # the movie folder is the top of a drive
                             side_effect=lambda path: os.path.realpath(path) == top or real(path))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.inside = cli.holding_dir_for(self.lib, Settings())
        self.assertEqual(self.inside, os.path.join(self.lib, Settings().holding_dirname))
        self.plan_inside()

    def plan_inside(self):
        """The plan a scan of the drive makes: make_plan's, with the holding folder inside."""
        make_plan(self.lib, self.report)
        path = os.path.join(self.report, "plan.json")
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
        plan["holding_dir"] = self.inside
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)

    def test_apply_and_tidy_are_error_events_and_make_nothing(self):
        for argv in (["apply", self.report], ["apply", self.report, "--yes"],
                     ["tidy", self.report], ["tidy", self.report, "--yes"]):
            with self.subTest(argv=argv):
                code, events, _err = self.run_json(argv)
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertEqual(events[-1]["event"], "error")
                self.assertIn("inside the movie folder", events[-1]["message"])
        self.assertFalse(os.path.lexists(self.inside))
        self.assertFalse(os.path.lexists(self.holding))
        self.assertTrue(self.lib_has(DUP) and self.lib_has(SAMPLE) and self.lib_has(JUNK))

    def test_history_lists_the_runs_there_and_not_the_plexignore(self):
        real_check = apply_mod.check_locations

        def tv_rule(plan, library, holding):
            if apply_mod._fold(holding) != apply_mod._fold(self.inside):
                real_check(plan, library, holding)
        with mock.patch.object(apply_mod, "check_locations", side_effect=tv_rule), \
                mock.patch.object(tidy_mod, "check_locations", side_effect=tv_rule):
            code, events, err = self.run_json(["apply", self.report, "--yes"])
            self.assertEqual(code, 0, err)
            cleanup = events[-1]["run_dir"]
            self.assertTrue(any(apply_mod.PLEXIGNORE_NAME in ev["message"] for ev in events
                                if ev["event"] == "log"))
            self.plan_inside()                       # a fresh scan, then the tidy-up
            code, events, err = self.run_json(["tidy", self.report, "--yes"])
            self.assertEqual(code, 0, err)
            tidy_run = events[-1]["run_dir"]
        self.assertEqual({os.path.dirname(cleanup), os.path.dirname(tidy_run)}, {self.inside})
        plexignore = os.path.join(self.inside, apply_mod.PLEXIGNORE_NAME)
        with open(plexignore, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), apply_mod.PLEXIGNORE_TEXT)
        code, events, err = self.run_json(["history", self.lib])
        self.assertEqual(code, 0, err)
        self.assertEqual(events[-1]["holding_dir"], self.inside)
        self.assertEqual([(r["kind"], r["run_dir"]) for r in events[-1]["runs"]],
                         [("tidy", tidy_run), ("cleanup", cleanup)])
        for run_dir in (tidy_run, cleanup):          # both undo cleanly; the .plexignore stays
            code, events, err = self.run_json(["undo", run_dir, "--yes"])
            self.assertEqual(code, 0, err)
            self.assertEqual(events[-1].get("left_in_holding", []), [])
        self.assertTrue(self.lib_has(DUP) and self.lib_has(SAMPLE) and self.lib_has(JUNK))
        self.assertTrue(os.path.isfile(plexignore))


if __name__ == "__main__":
    unittest.main()
