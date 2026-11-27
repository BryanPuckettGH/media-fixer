"""Tests for plexfixer.cli: arguments, safety checks, exit codes, progress output.

Every test works in TemporaryDirectory folders. The tiny libraries here hold
fake video bytes, so the scans use --no-probe (or a missing ffprobe on purpose).
In-process runs always pass --out and --cache-dir, so nothing is written into
the project's reports folder, and the web browser is never really opened.
"""
from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from plexfixer import cli  # noqa: E402
from plexfixer.models import MovieUnit, FileEntry, Settings  # noqa: E402

MB = 1024 * 1024


def make_library(root: str) -> None:
    """A tiny library: two copies of one movie, a junk file and a .DS_Store (fake bytes)."""
    files = {
        "Kung Fu Panda 3 (2016) 1080p/Kung Fu Panda 3 (2016) 1080p.mkv": b"\x1aE\xdf\xa3" + b"1" * 4000,
        "Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p.mkv": b"\x1aE\xdf\xa3" + b"7" * 3000,
        "Kung Fu Panda 3 (2016) 720p/www.YTS.MX.jpg": b"\xff\xd8advert",
        "Alien (1979)/Alien (1979).mp4": b"\x00\x00\x00\x18ftypmp42" + b"a" * 2000,
        ".DS_Store": b"\x00\x00\x00\x01Bud1",
    }
    for rel, data in files.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)


def tree(root: str):
    """Every folder and file below root, with sizes and modification times."""
    out = []
    for folder, dirs, files in os.walk(root):
        rel = os.path.relpath(folder, root)
        out.extend(("d", os.path.join(rel, d)) for d in sorted(dirs))
        for name in sorted(files):
            st = os.lstat(os.path.join(folder, name))
            out.append(("f", os.path.join(rel, name), st.st_size, st.st_mtime_ns))
    return sorted(out)


def run_main(argv):
    """Run cli.main in-process; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def run_subprocess(args, timeout=120):
    """python -m plexfixer <args> in a subprocess from the project folder."""
    env = dict(os.environ)
    env.pop("PLEXFIXER_DEBUG", None)
    return subprocess.run([sys.executable, "-m", "plexfixer"] + list(args), cwd=PROJECT, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)


class TempLibraryCase(unittest.TestCase):
    """A fresh tiny library plus a separate place for reports and the cache."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="plexfixer-cli-")
        self.base = os.path.realpath(self._tmp.name)
        self.lib = os.path.join(self.base, "Movies")
        os.makedirs(self.lib)
        make_library(self.lib)
        self.out = os.path.join(self.base, "report")
        self.cache = os.path.join(self.base, "cache")
        self.before = tree(self.lib)

    def tearDown(self):
        self._tmp.cleanup()

    def assertLibraryUnchanged(self):
        self.assertEqual(tree(self.lib), self.before)

    def scan_args(self, *extra):
        return ["scan", self.lib, "--out", self.out, "--cache-dir", self.cache, "--no-open"] + list(extra)


# ---------------------------------------------------------------------------
# Help and arguments
# ---------------------------------------------------------------------------

class HelpTests(unittest.TestCase):
    def test_main_help_is_plain_english(self):
        result = run_subprocess(["--help"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("NEVER changes, moves or deletes anything", result.stdout)
        self.assertIn("python3 -m plexfixer scan", result.stdout)
        self.assertIn("scan --help", result.stdout)

    def test_scan_help_lists_every_option(self):
        result = run_subprocess(["scan", "--help"])
        self.assertEqual(result.returncode, 0, result.stderr)
        for option in ("--out", "--no-probe", "--workers", "--keep-1080p-with-4k", "--min-quality",
                       "--ffprobe", "--online", "--no-open", "--quiet", "--cache-dir"):
            self.assertIn(option, result.stdout)
        self.assertIn("Nothing in the movie folder is changed", result.stdout)
        self.assertIn("Examples:", result.stdout)

    def test_no_arguments_prints_help_and_exits_2(self):
        code, out, err = run_main([])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("scan", err)

    def test_bad_option_values_exit_2(self):
        for argv in (["scan"], ["scan", ".", "--workers", "0"], ["scan", ".", "--workers", "x"],
                     ["scan", ".", "--min-quality", "1080"], ["frobnicate"]):
            with self.subTest(argv=argv):
                code, out, err = run_main(argv)
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertIn("Problem", err)

    def test_version(self):
        code, out, err = run_main(["--version"])
        self.assertEqual(code, 0)
        self.assertIn("Plex Fixer", out + err)

    def test_settings_from_options(self):
        args = cli.build_parser().parse_args(
            ["scan", "/x", "--keep-1080p-with-4k", "--min-quality", "720", "--workers", "3"])
        settings = cli.make_settings(args)
        self.assertEqual((settings.min_tier, settings.keep_1080p_with_4k, settings.workers),
                         (720, True, 3))
        defaults = cli.make_settings(cli.build_parser().parse_args(["scan", "/x"]))
        self.assertEqual(defaults.min_tier, Settings().min_tier)
        self.assertFalse(defaults.keep_1080p_with_4k)
        self.assertFalse(defaults.four_k_only)

    def test_4k_only_option(self):
        args = cli.build_parser().parse_args(["scan", "/x", "--4k-only"])
        settings = cli.make_settings(args)
        self.assertTrue(settings.four_k_only)
        self.assertFalse(settings.keep_1080p_with_4k)

    def test_4k_options_cannot_be_combined(self):
        code, _out, err = run_main(["scan", "/x", "--4k-only", "--keep-1080p-with-4k"])
        self.assertEqual(code, 2)
        self.assertIn("not allowed with", err)

    def test_saved_4k_choice(self):
        parse = cli.build_parser().parse_args
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config.local.json")
            self.assertIsNone(cli.saved_four_k_choice(tmp))          # no file yet
            for value, only, both in (("4k-only", True, False), ("Keep-Both", False, True),
                                      ("maybe", False, False)):
                with open(cfg, "w", encoding="utf-8") as fh:
                    json.dump({"four_k": value, "tmdb_api_key": ""}, fh)
                settings = cli.make_settings(parse(["scan", "/x"]), project_dir=tmp)
                self.assertEqual((settings.four_k_only, settings.keep_1080p_with_4k), (only, both))
            # an option on the command line beats the saved choice
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"four_k": "4k-only"}, fh)
            settings = cli.make_settings(parse(["scan", "/x", "--keep-1080p-with-4k"]),
                                         project_dir=tmp)
            self.assertEqual((settings.four_k_only, settings.keep_1080p_with_4k), (False, True))
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("{not json")
            self.assertIsNone(cli.saved_four_k_choice(tmp))


# ---------------------------------------------------------------------------
# Safety checks and exit codes (subprocess, like a real run)
# ---------------------------------------------------------------------------

class SafetyTests(TempLibraryCase):
    def test_out_inside_library_exits_2_and_creates_nothing(self):
        inside = os.path.join(self.lib, "reports here")
        result = run_subprocess(["scan", self.lib, "--out", inside, "--no-open", "--no-probe",
                                 "--cache-dir", self.cache])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("inside the movie folder", result.stderr)
        self.assertFalse(os.path.exists(inside))
        self.assertFalse(os.path.exists(self.cache))
        self.assertLibraryUnchanged()

    def test_out_equal_to_library_exits_2(self):
        code, out, err = run_main(["scan", self.lib, "--out", self.lib, "--no-probe",
                                   "--cache-dir", self.cache, "--no-open"])
        self.assertEqual(code, 2)
        self.assertLibraryUnchanged()

    def test_out_inside_library_with_other_case_exits_2(self):
        upper = os.path.join(self.lib.upper(), "Report")
        if not os.path.isdir(self.lib.upper()):
            self.skipTest("this disk tells upper and lower case apart")
        code, out, err = run_main(["scan", self.lib, "--out", upper, "--no-probe",
                                   "--cache-dir", self.cache, "--no-open"])
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(upper))
        self.assertLibraryUnchanged()

    def test_out_through_a_symlink_into_the_library_exits_2(self):
        link = os.path.join(self.base, "sneaky")
        try:
            os.symlink(self.lib, link)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available")
        target = os.path.join(link, "report")
        code, out, err = run_main(["scan", self.lib, "--out", target, "--no-probe",
                                   "--cache-dir", self.cache, "--no-open"])
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "report")))
        self.assertLibraryUnchanged()

    def test_cache_dir_inside_library_exits_2(self):
        inside = os.path.join(self.lib, ".cache")
        code, out, err = run_main(["scan", self.lib, "--out", self.out, "--no-probe",
                                   "--cache-dir", inside, "--no-open"])
        self.assertEqual(code, 2)
        self.assertIn("cache folder", err)
        self.assertFalse(os.path.exists(inside))
        self.assertFalse(os.path.exists(self.out))
        self.assertLibraryUnchanged()

    def test_missing_library_exits_2(self):
        missing = os.path.join(self.base, "No Such Folder")
        result = run_subprocess(["scan", missing, "--out", self.out, "--no-open", "--no-probe"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("not found", result.stderr)
        self.assertFalse(os.path.exists(self.out))

    def test_file_instead_of_folder_exits_2(self):
        path = os.path.join(self.lib, ".DS_Store")
        code, out, err = run_main(["scan", path, "--out", self.out, "--no-probe", "--no-open"])
        self.assertEqual(code, 2)
        self.assertIn("not a folder", err)

    def test_out_that_is_a_file_exits_2(self):
        path = os.path.join(self.base, "a file")
        with open(path, "w") as fh:
            fh.write("x")
        code, out, err = run_main(["scan", self.lib, "--out", path, "--no-probe",
                                   "--cache-dir", self.cache, "--no-open"])
        self.assertEqual(code, 2)

    def test_missing_ffprobe_exits_3_with_install_hint(self):
        result = run_subprocess(["scan", self.lib, "--out", self.out, "--no-open",
                                 "--cache-dir", self.cache, "--ffprobe", "/nonexistent/ffprobe"])
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("brew install ffmpeg", result.stderr)
        self.assertIn("winget install Gyan.FFmpeg", result.stderr)
        self.assertIn("--no-probe", result.stderr)
        self.assertFalse(os.path.exists(self.out))
        self.assertLibraryUnchanged()

    def test_no_probe_works_without_ffmpeg(self):
        env_path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep)
                                   if not os.path.exists(os.path.join(p, "ffprobe")))
        env = dict(os.environ, PATH=env_path)
        env.pop("PLEXFIXER_FFPROBE", None)
        result = subprocess.run(
            [sys.executable, "-m", "plexfixer", "scan", self.lib, "--out", self.out, "--no-open",
             "--no-probe", "--ffprobe", "/nonexistent/ffprobe", "--cache-dir", self.cache],
            cwd=PROJECT, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(os.listdir(self.out)), ["duplicates.csv", "plan.json", "report.html"])
        with open(os.path.join(self.out, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertFalse(plan["summary"]["probed"])
        self.assertTrue(all(u["probe"] is None for u in plan["scan"]["units"]))
        self.assertIn("not checked", result.stdout)
        self.assertLibraryUnchanged()


# ---------------------------------------------------------------------------
# Whole runs in-process (fast; the browser and ffprobe are faked)
# ---------------------------------------------------------------------------

class RunTests(TempLibraryCase):
    def test_no_probe_run_writes_the_report_and_a_summary(self):
        with mock.patch.object(cli.webbrowser, "open", return_value=True) as opened:
            code, out, err = run_main(self.scan_args("--no-probe"))
        self.assertEqual(code, 0, err)
        opened.assert_not_called()
        self.assertIn("Nothing in your movie folder was changed", out)
        self.assertIn("Duplicate movies:", out)
        self.assertIn(os.path.join(self.out, "report.html"), out)
        with open(os.path.join(self.out, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertEqual(plan["root"], self.lib)
        self.assertEqual(plan["holding_dir"], os.path.join(self.base, "_Plex Fixer Holding"))
        self.assertFalse(os.path.exists(plan["holding_dir"]))
        self.assertEqual(plan["summary"]["units"], 3)
        self.assertEqual(plan["summary"]["duplicate_groups"], 1)
        self.assertEqual(plan["summary"]["report_dir"], self.out)
        datetime.datetime.fromisoformat(plan["created_at"])
        self.assertLibraryUnchanged()

    def test_browser_opens_without_no_open(self):
        args = [a for a in self.scan_args("--no-probe") if a != "--no-open"]
        with mock.patch.object(cli.webbrowser, "open", return_value=True) as opened:
            code, out, err = run_main(args)
        self.assertEqual(code, 0, err)
        opened.assert_called_once()
        self.assertTrue(opened.call_args[0][0].startswith("file://"))
        self.assertTrue(opened.call_args[0][0].endswith("report.html"))

    def test_quiet_prints_only_the_report_path(self):
        code, out, err = run_main(self.scan_args("--no-probe", "--quiet"))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip().splitlines(), ["Report: " + os.path.join(self.out, "report.html")])
        self.assertEqual(err, "")

    def test_progress_in_a_pipe_has_no_counter_lines(self):
        code, out, err = run_main(self.scan_args("--no-probe"))
        self.assertEqual(code, 0, err)
        self.assertNotIn("\r", err)
        self.assertNotRegex(err, r"\d of \d")
        self.assertIn("Scan finished", err)

    def test_probing_uses_the_ffprobe_that_was_found(self):
        from plexfixer.models import ProbeInfo
        seen = {}

        def fake_probe_many(jobs, ffprobe, workers=8, timeout_s=60, cache=None, progress=None):
            seen.update(jobs=jobs, ffprobe=ffprobe, workers=workers, cache=cache)
            for i in range(len(jobs)):
                progress(i + 1, len(jobs))
            return {path: ProbeInfo(ok=True, width=1920, height=800, tier=1080, tier_label="1080p",
                                    duration_s=5700.0, bit_rate=8_000_000)
                    for path, _size, _mtime in jobs}

        with mock.patch.object(cli.probe_mod, "find_ffprobe", return_value="/fake/ffprobe"), \
                mock.patch.object(cli.probe_mod, "probe_many", side_effect=fake_probe_many):
            code, out, err = run_main(self.scan_args("--workers", "3"))
        self.assertEqual(code, 0, err)
        self.assertEqual(seen["ffprobe"], "/fake/ffprobe")
        self.assertEqual(seen["workers"], 3)
        self.assertEqual(seen["cache"].path, os.path.join(self.cache, "probe_cache.json"))
        paths = sorted(job[0] for job in seen["jobs"])
        self.assertEqual(len(paths), 3)
        self.assertTrue(all(p.startswith(self.lib + os.sep) for p in paths))
        with open(os.path.join(self.out, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertTrue(all(u["probe"]["ok"] for u in plan["scan"]["units"]))
        self.assertTrue(plan["summary"]["probed"])
        self.assertEqual(plan["summary"]["probe"]["files"], 3)

    def test_ctrl_c_exits_130(self):
        with mock.patch.object(cli.scan_mod, "scan_library", side_effect=KeyboardInterrupt):
            code, out, err = run_main(self.scan_args("--no-probe"))
        self.assertEqual(code, cli.EXIT_INTERRUPTED)
        self.assertIn("Nothing in your movie folder was changed", err)
        self.assertFalse(os.path.exists(self.out), "the empty report folder should be removed")
        self.assertLibraryUnchanged()

    def test_ctrl_c_during_probing_exits_130(self):
        def interrupted(*args, **kwargs):
            raise KeyboardInterrupt

        with mock.patch.object(cli.probe_mod, "find_ffprobe", return_value="/fake/ffprobe"), \
                mock.patch.object(cli.probe_mod, "probe_many", side_effect=interrupted):
            code, out, err = run_main(self.scan_args())
        self.assertEqual(code, cli.EXIT_INTERRUPTED)
        self.assertFalse(os.path.exists(self.out))

    def test_an_existing_report_folder_is_kept_on_failure(self):
        os.makedirs(self.out)
        with mock.patch.object(cli.scan_mod, "scan_library", side_effect=KeyboardInterrupt):
            code, out, err = run_main(self.scan_args("--no-probe"))
        self.assertEqual(code, cli.EXIT_INTERRUPTED)
        self.assertTrue(os.path.isdir(self.out))

    def test_report_write_failure_exits_1(self):
        with mock.patch.object(cli.report_mod, "write_report", side_effect=OSError("disk full")):
            code, out, err = run_main(self.scan_args("--no-probe"))
        self.assertEqual(code, cli.EXIT_ERROR)
        self.assertIn("could not be written", err)
        self.assertIn("disk full", err)

    def test_unexpected_error_exits_1_with_a_plain_message(self):
        with mock.patch.object(cli.decide_mod, "decide", side_effect=RuntimeError("boom")):
            code, out, err = run_main(self.scan_args("--no-probe"))
        self.assertEqual(code, cli.EXIT_ERROR)
        self.assertIn("Something went wrong: RuntimeError: boom", err)
        self.assertNotIn("Traceback", err)

    def test_online_without_keys_carries_on(self):
        # --online-source tmdb: TMDB only (without it, "auto" would use the free lookup;
        # tests/test_bridge.py checks that with a fake one, never the network)
        empty = {"tmdb_api_key": None, "tmdb_read_token": None, "fanart_api_key": None}
        with mock.patch("plexfixer.online.load_config", return_value=empty):
            code, out, err = run_main(self.scan_args("--no-probe", "--online",
                                                     "--online-source", "tmdb"))
        self.assertEqual(code, 0, err)
        self.assertIn("TMDB key is missing", err)
        self.assertIn("themoviedb.org", err)
        with open(os.path.join(self.out, "plan.json"), encoding="utf-8") as fh:
            self.assertFalse(json.load(fh)["summary"]["online"])

    def test_online_lookup_is_used_and_its_problems_are_shown(self):
        class FakeLookup:
            errors = ["TMDB could not be reached (network problem)"]
            disabled_reason = None
            fanart_disabled_reason = None

            def __init__(self):
                self.asked = []

            def identify(self, parsed, duration_s=None):
                self.asked.append(parsed.title)
                return None

        fake = FakeLookup()
        keys = {"tmdb_api_key": "k", "tmdb_read_token": None, "fanart_api_key": "f"}
        with mock.patch("plexfixer.online.load_config", return_value=keys), \
                mock.patch("plexfixer.online.build_lookup", return_value=fake) as built:
            code, out, err = run_main(self.scan_args("--no-probe", "--online"))
        self.assertEqual(code, 0, err)
        self.assertEqual(built.call_args[1]["cache_dir"], self.cache)
        self.assertTrue(fake.asked, "the lookup was never asked")
        self.assertIn("Online lookup: TMDB could not be reached", err)

    def test_default_out_dir_is_dated_and_inside_reports(self):
        with tempfile.TemporaryDirectory() as reports:
            now = datetime.datetime(2026, 11, 7, 17, 56, 3)
            first = cli.default_out_dir(now, reports)
            self.assertEqual(first, os.path.join(reports, "2026-11-07_17-56-03"))
            os.makedirs(first)
            self.assertEqual(cli.default_out_dir(now, reports), first + "_2")
        self.assertEqual(cli.default_reports_dir(), os.path.join(PROJECT, "reports"))


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

class HelperTests(unittest.TestCase):
    def test_is_same_or_inside(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = os.path.join(tmp, "Movies")
            os.makedirs(lib)
            self.assertTrue(cli.is_same_or_inside(lib, lib))
            self.assertTrue(cli.is_same_or_inside(lib + os.sep, lib))
            self.assertTrue(cli.is_same_or_inside(os.path.join(lib, "a", "b"), lib))
            self.assertFalse(cli.is_same_or_inside(lib + " 2", lib))
            self.assertFalse(cli.is_same_or_inside(os.path.join(tmp, "Movies2", "x"), lib))
            self.assertFalse(cli.is_same_or_inside(tmp, lib))
            with mock.patch.object(cli, "_ignores_case", return_value=True):
                self.assertTrue(cli.is_same_or_inside(os.path.join(tmp, "MOVIES", "x"), lib))
            with mock.patch.object(cli, "_ignores_case", return_value=False):
                if os.path.normcase("A") == "A":     # not Windows
                    self.assertFalse(cli.is_same_or_inside(os.path.join(tmp, "MOVIES", "x"), lib))

    def test_unicode_forms_compare_equal(self):
        with tempfile.TemporaryDirectory() as tmp:
            nfc = os.path.join(tmp, "Am\u00e9lie")
            nfd = os.path.join(tmp, "Ame\u0301lie")
            self.assertTrue(cli.is_same_or_inside(os.path.join(nfd, "x"), nfc))

    def test_holding_dir(self):
        settings = Settings()
        with tempfile.TemporaryDirectory() as tmp:
            lib = os.path.join(os.path.realpath(tmp), "Movies")
            os.makedirs(lib)
            self.assertEqual(cli.holding_dir_for(lib, settings),
                             os.path.join(os.path.realpath(tmp), "_Plex Fixer Holding"))
            with mock.patch.object(cli.os.path, "ismount", return_value=True):
                self.assertEqual(cli.holding_dir_for(lib, settings),
                                 os.path.join(lib, "_Plex Fixer Holding"))
        root = os.path.abspath(os.sep)
        self.assertEqual(cli.holding_dir_for(root, settings), os.path.join(root, "_Plex Fixer Holding"))

    def test_local_timestamp_has_an_offset_and_reads_back(self):
        from plexfixer import report
        stamp = cli.local_timestamp(datetime.datetime(2026, 11, 7, 17, 56, 3, 123456))
        self.assertTrue(stamp.startswith("2026-11-07T17:56:03"))
        self.assertRegex(stamp, r"[+-]\d\d:\d\d$")
        self.assertEqual(report.format_date(stamp), ("November 7, 2026", "5:56 PM"))

    def test_resolve_cache_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = os.path.join(tmp, "Movies")
            os.makedirs(lib)
            path, note = cli.resolve_cache_dir(os.path.join(tmp, "c"), lib, environ={})
            self.assertEqual((path, note), (os.path.join(tmp, "c"), None))
            path, note = cli.resolve_cache_dir(None, lib, environ={cli.CACHE_ENV: os.path.join(tmp, "e")})
            self.assertEqual(path, os.path.join(tmp, "e"))
            path, note = cli.resolve_cache_dir(None, lib, environ={})
            self.assertEqual(path, os.path.join(PROJECT, "reports", ".cache"))
            with self.assertRaises(cli.UsageError):
                cli.resolve_cache_dir(os.path.join(lib, "c"), lib, environ={})
            # the project folder inside the library: the default cache is kept in memory
            path, note = cli.resolve_cache_dir(None, PROJECT, environ={})
            self.assertIsNone(path)
            self.assertIn("not remembered", note)

    def test_probe_jobs_use_absolute_paths_and_skip_disc_images(self):
        class FakeFS:
            def abspath(self, rel):
                return "/lib/" + rel

        def unit(rel, size=10):
            entry = FileEntry(relpath=rel, name=rel.rsplit("/", 1)[-1], size=size, mtime=5.0, kind="video")
            return MovieUnit(id=rel, folder_relpath=rel.rsplit("/", 1)[0], container_relpath=None,
                             videos=[entry])

        units = [unit("A (2000)/A (2000).mkv"), unit("Disc (2001)/Disc.ISO"),
                 MovieUnit(id="x", folder_relpath="x", container_relpath=None, videos=[])]
        jobs, paths = cli.probe_jobs(units, FakeFS())
        self.assertEqual(jobs, [("/lib/A (2000)/A (2000).mkv", 10, 5.0)])
        self.assertEqual(paths, {"A (2000)/A (2000).mkv": "/lib/A (2000)/A (2000).mkv"})

    def test_progress_on_a_terminal_rewrites_one_line(self):
        stream = io.StringIO()
        progress = cli.Progress(stream, tty=True)
        progress.status("Checking video files: 1 of 3", force=True)
        progress.status("Checking video files: 2 of 3", force=True)
        progress.phase("Checked 3 video files")
        text = stream.getvalue()
        self.assertEqual(text.count("\r"), 4)
        self.assertTrue(text.endswith("Checked 3 video files\n"))

    def test_progress_in_a_pipe_and_quiet(self):
        stream = io.StringIO()
        progress = cli.Progress(stream, tty=False)
        progress.scan_message("Reading folder 3 of 10: Alien")
        progress.scan_message("Sorting the files into movies")
        self.assertEqual(stream.getvalue(), "Sorting the files into movies\n")
        quiet = io.StringIO()
        progress = cli.Progress(quiet, quiet=True, tty=True)
        progress.status("x", force=True)
        progress.phase("y")
        self.assertEqual(quiet.getvalue(), "")

    def test_long_status_lines_are_cut_to_the_terminal_width(self):
        stream = io.StringIO()
        progress = cli.Progress(stream, tty=True)
        with mock.patch.object(cli.shutil, "get_terminal_size", return_value=os.terminal_size((40, 20))):
            progress.status("Reading folder 1 of 2: " + "x" * 200, force=True)
        line = stream.getvalue().lstrip("\r")
        self.assertLessEqual(len(line), 39)
        self.assertTrue(line.endswith("..."))


if __name__ == "__main__":
    unittest.main()
