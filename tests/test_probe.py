"""Tests for plexfixer.probe (unittest only; run from the project folder).

ffprobe JSON fixtures come from real files. Tests that run programs use only
files created in a TemporaryDirectory: tiny ffmpeg clips (skipped when ffmpeg
is missing) and a fake "ffprobe" Python script (skipped on Windows).
"""
import dataclasses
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

from plexfixer import probe as probe_mod
from plexfixer.models import PARTIAL_EXTS, VIDEO_EXTS, ProbeInfo
from plexfixer.probe import (
    ERR_NO_VIDEO, ProbeCache, cache_key, compute_tier, find_ffprobe, parse_ffprobe_json,
    probe_file, probe_many, short_ffprobe_error,
)

HERE = os.path.dirname(os.path.abspath(__file__))
FFPROBE_DIR = os.path.join(HERE, "fixtures", "ffprobe")
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")
FFMPEG = shutil.which("ffmpeg")
REAL_FFPROBE = shutil.which("ffprobe")
CAN_FAKE = os.name != "nt" and " " not in sys.executable


def load_fixture(name):
    with open(os.path.join(FFPROBE_DIR, name), encoding="utf-8") as fh:
        return json.load(fh)


def fixture_text(name):
    with open(os.path.join(FFPROBE_DIR, name), encoding="utf-8") as fh:
        return fh.read()


def video_stream(**kw):
    s = {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 800,
         "pix_fmt": "yuv420p", "disposition": {"attached_pic": 0}}
    s.update(kw)
    return s


FAKE_FFPROBE = '''#!{python}
# Fake ffprobe for tests. The "video" file it is pointed at holds a JSON spec:
#   {{"stdout": "...", "stderr": "...", "exit": 0, "sleep": 0, "pidfile": "..."}}
# Every call leaves one file in CALLS_DIR so tests can count calls.
import json, os, sys, time
CALLS_DIR = {calls_dir!r}
path = sys.argv[-1]
with open(os.path.join(CALLS_DIR, "%d-%d.call" % (os.getpid(), time.time_ns())), "w") as fh:
    fh.write(path)
try:
    with open(path, encoding="utf-8") as fh:
        spec = json.load(fh)
except Exception:
    sys.stdout.write("{{\\n\\n}}\\n")
    sys.stderr.write(path + ": Invalid data found when processing input\\n")
    sys.exit(1)
if spec.get("pidfile"):
    with open(spec["pidfile"], "w") as fh:
        fh.write(str(os.getpid()))
time.sleep(spec.get("sleep", 0))
sys.stdout.write(spec.get("stdout", "{{}}"))
sys.stderr.write(spec.get("stderr", "").replace("{{path}}", path))
sys.stdout.flush()
sys.exit(spec.get("exit", 0))
'''


class FakeFfprobeMixin:
    """Creates a temp dir with a fake ffprobe; kills anything it left running."""

    def setUp(self):
        if not CAN_FAKE:
            self.skipTest("fake ffprobe script needs a POSIX system")
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.calls_dir = os.path.join(self.tmp, "calls")
        os.mkdir(self.calls_dir)
        self.fake = os.path.join(self.tmp, "ffprobe")
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(FAKE_FFPROBE.format(python=sys.executable, calls_dir=self.calls_dir))
        os.chmod(self.fake, 0o755)
        self.pidfiles = []

    def tearDown(self):
        for pidfile in self.pidfiles:
            try:
                with open(pidfile) as fh:
                    os.kill(int(fh.read().strip()), signal.SIGKILL)
            except (OSError, ValueError):
                pass
        _wait_for_ffprobe_threads()
        self._tmp.cleanup()

    def calls(self):
        return len(os.listdir(self.calls_dir))

    def make_video(self, name, stdout=None, stderr="", exit_code=0, sleep=0.0, pid=False):
        """Write a fake 'video' whose content tells the fake ffprobe what to print."""
        path = os.path.join(self.tmp, name)
        spec = {"stdout": stdout if stdout is not None else "{}", "stderr": stderr,
                "exit": exit_code, "sleep": sleep}
        if pid:
            spec["pidfile"] = path + ".pid"
            self.pidfiles.append(spec["pidfile"])
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(spec, fh)
        return path


def _wait_for_ffprobe_threads(limit_s=15.0):
    """Wait (bounded) until probe_many's worker threads have all finished."""
    end = time.monotonic() + limit_s
    while time.monotonic() < end:
        if not [t for t in threading.enumerate() if t.name.startswith("ffprobe")]:
            return
        time.sleep(0.05)


def fixture_stdout(width, height):
    return json.dumps({"streams": [video_stream(width=width, height=height)],
                       "format": {"format_name": "matroska,webm", "duration": "100.0",
                                  "bit_rate": "5000000"}})


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------

class ComputeTierTests(unittest.TestCase):
    def test_spec_table(self):
        table = {
            (3840, 1600): (2160, "4K"), (3840, 2160): (2160, "4K"), (1920, 800): (1080, "1080p"),
            (1920, 1080): (1080, "1080p"), (1280, 544): (720, "720p"), (1280, 720): (720, "720p"),
            (720, 576): (576, "576p"), (704, 384): (480, "480p"), (720, 480): (480, "480p"),
            (672, 288): (360, "360p"), (640, 360): (360, "360p"), (320, 240): (240, "240p"),
            (426, 240): (240, "240p"), (256, 144): (144, "144p"), (1, 1): (144, "144p"),
            (0, 0): (0, "unknown"),
        }
        for (w, h), expected in table.items():
            with self.subTest(size=f"{w}x{h}"):
                self.assertEqual(compute_tier(w, h), expected)

    def test_boundaries(self):
        self.assertEqual(compute_tier(0, 1800), (2160, "4K"))
        self.assertEqual(compute_tier(0, 1799), (1080, "1080p"))
        self.assertEqual(compute_tier(0, 900), (1080, "1080p"))
        self.assertEqual(compute_tier(0, 899), (720, "720p"))
        self.assertEqual(compute_tier(0, 650), (720, "720p"))
        self.assertEqual(compute_tier(0, 540), (576, "576p"))
        self.assertEqual(compute_tier(0, 380), (480, "480p"))
        self.assertEqual(compute_tier(0, 379), (360, "360p"))
        self.assertEqual(compute_tier(0, 300), (360, "360p"))
        self.assertEqual(compute_tier(0, 200), (240, "240p"))
        self.assertEqual(compute_tier(0, 199), (144, "144p"))

    def test_bad_input(self):
        for w, h in ((None, None), (-5, -5), ("1920", "800"), ("x", "y"), (float("nan"), 0)):
            with self.subTest(w=w, h=h):
                tier = compute_tier(w, h)  # type: ignore[arg-type]
                self.assertIsInstance(tier, tuple)
        self.assertEqual(compute_tier("1920", "800"), (1080, "1080p"))  # type: ignore[arg-type]
        self.assertEqual(compute_tier(-5, -5), (0, "unknown"))


class ParseFixtureTests(unittest.TestCase):
    def test_mp4_h264_720p(self):
        info = parse_ffprobe_json(load_fixture("mp4_h264_720p.json"))
        self.assertTrue(info.ok)
        self.assertIsNone(info.error)
        self.assertEqual((info.width, info.height), (1280, 544))
        self.assertEqual((info.tier, info.tier_label), (720, "720p"))
        self.assertEqual(info.video_codec, "h264")
        self.assertEqual(info.bit_rate, 1025558)
        self.assertEqual(info.bit_depth, 8)
        self.assertIsNone(info.hdr)
        self.assertEqual((info.audio_codec, info.audio_channels), ("aac", 2))
        self.assertEqual(info.container, "mov")
        self.assertAlmostEqual(info.duration_s, 5694.698, places=3)

    def test_mkv_hevc_2160p_sdr_has_dolby_vision(self):
        info = parse_ffprobe_json(load_fixture("mkv_hevc_2160p_sdr.json"))
        self.assertTrue(info.ok)
        self.assertEqual((info.width, info.height), (3840, 2076))
        self.assertEqual((info.tier, info.tier_label), (2160, "4K"))
        self.assertEqual(info.video_codec, "hevc")
        self.assertEqual(info.hdr, "DV")
        self.assertEqual(info.bit_depth, 10)
        self.assertEqual(info.container, "matroska")
        self.assertEqual((info.audio_codec, info.audio_channels), ("aac", 6))

    def test_mkv_hevc_2160p_hdr(self):
        info = parse_ffprobe_json(load_fixture("mkv_hevc_2160p_hdr.json"))
        self.assertTrue(info.ok)
        self.assertEqual((info.width, info.height), (3840, 1600))
        self.assertEqual((info.tier, info.tier_label), (2160, "4K"))
        self.assertEqual(info.bit_depth, 10)
        self.assertIsNone(info.hdr)  # tagged bt709: HDR tags are unreliable, informational only
        self.assertAlmostEqual(info.duration_s, 8765.301, places=3)

    def test_m4v_480p_is_really_360p(self):
        info = parse_ffprobe_json(load_fixture("m4v_480p.json"))
        self.assertEqual((info.width, info.height), (672, 288))
        self.assertEqual((info.tier, info.tier_label), (360, "360p"))

    def test_avi_480p_sample(self):
        info = parse_ffprobe_json(load_fixture("avi_480p_sample.json"))
        self.assertEqual((info.width, info.height), (704, 384))
        self.assertEqual((info.tier, info.tier_label), (480, "480p"))
        self.assertEqual(info.video_codec, "mpeg4")
        self.assertEqual(info.container, "avi")
        self.assertEqual((info.audio_codec, info.audio_channels), ("ac3", 6))

    def test_partial_download(self):
        info = parse_ffprobe_json(load_fixture("partial_download.json"))
        self.assertFalse(info.ok)
        self.assertEqual(info.error, ERR_NO_VIDEO)
        self.assertEqual((info.tier, info.tier_label), (0, "unknown"))

    def test_every_fixture_parses(self):
        names = sorted(n for n in os.listdir(FFPROBE_DIR) if n.endswith(".json"))
        self.assertEqual(len(names), 6)
        for name in names:
            with self.subTest(name=name):
                info = parse_ffprobe_json(load_fixture(name))
                self.assertIsInstance(info, ProbeInfo)
                self.assertEqual(info.ok, name != "partial_download.json")


class ParseCraftedTests(unittest.TestCase):
    def test_attached_pic_before_real_stream_is_ignored(self):
        data = {"streams": [
            {"codec_type": "video", "codec_name": "mjpeg", "width": 600, "height": 900,
             "disposition": {"attached_pic": 1}},
            video_stream(codec_name="hevc", width=3840, height=1600),
        ], "format": {"duration": "100", "bit_rate": "1000"}}
        info = parse_ffprobe_json(data)
        self.assertTrue(info.ok)
        self.assertEqual((info.width, info.height, info.video_codec), (3840, 1600, "hevc"))
        self.assertEqual(info.tier_label, "4K")

    def test_picture_codecs_ignored_without_disposition(self):
        data = {"streams": [{"codec_type": "video", "codec_name": "png", "width": 1000, "height": 1500},
                            video_stream(width=1280, height=544)]}
        self.assertEqual(parse_ffprobe_json(data).tier, 720)

    def test_only_cover_art_means_no_video(self):
        data = {"streams": [{"codec_type": "video", "codec_name": "mjpeg", "width": 600,
                             "height": 900, "disposition": {"attached_pic": 1}},
                            {"codec_type": "audio", "codec_name": "mp3", "channels": 2}],
                "format": {"duration": "200"}}
        info = parse_ffprobe_json(data)
        self.assertFalse(info.ok)
        self.assertEqual(info.error, ERR_NO_VIDEO)
        self.assertEqual(info.audio_codec, "mp3")

    def test_video_stream_without_size(self):
        info = parse_ffprobe_json({"streams": [video_stream(width=0, height=0)]})
        self.assertFalse(info.ok)
        self.assertIn("picture size", info.error)
        self.assertEqual(info.video_codec, "h264")

    def test_prefers_stream_with_size(self):
        data = {"streams": [video_stream(width=0, height=0), video_stream(width=1920, height=1080)]}
        self.assertEqual(parse_ffprobe_json(data).tier, 1080)

    def test_hdr_kinds(self):
        cases = [
            ({"color_transfer": "smpte2084"}, "HDR10"),
            ({"color_transfer": "smpte2084", "side_data_list": [
                {"side_data_type": "Mastering display metadata"},
                {"side_data_type": "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"}]}, "HDR10+"),
            ({"color_transfer": "arib-std-b67"}, "HLG"),
            ({"color_transfer": "smpte2084", "side_data_list": [
                {"side_data_type": "DOVI configuration record"}]}, "DV"),
            ({"color_transfer": "bt709"}, None),
            ({"pix_fmt": "yuv420p10le"}, None),
            ({"side_data_list": "garbage"}, None),
        ]
        for extra, expected in cases:
            with self.subTest(extra=extra):
                info = parse_ffprobe_json({"streams": [video_stream(**extra)]})
                self.assertEqual(info.hdr, expected)

    def test_bit_rate_computed_when_missing(self):
        data = {"streams": [video_stream()], "format": {"duration": "100.0"}}
        self.assertEqual(parse_ffprobe_json(data, file_size=125_000_000).bit_rate, 10_000_000)
        data["format"]["size"] = "250000000"
        self.assertEqual(parse_ffprobe_json(data).bit_rate, 20_000_000)
        self.assertEqual(parse_ffprobe_json(data, file_size=125_000_000).bit_rate, 10_000_000)
        data["format"]["bit_rate"] = "N/A"
        self.assertEqual(parse_ffprobe_json(data).bit_rate, 20_000_000)
        self.assertIsNone(parse_ffprobe_json({"streams": [video_stream()]}).bit_rate)

    def test_duration_sources(self):
        info = parse_ffprobe_json({"streams": [video_stream(duration="61.5")], "format": {}})
        self.assertEqual(info.duration_s, 61.5)
        info = parse_ffprobe_json({"streams": [video_stream(tags={"DURATION": "02:26:05.300000000"})]})
        self.assertAlmostEqual(info.duration_s, 8765.3, places=3)
        info = parse_ffprobe_json({"streams": [video_stream()], "format": {"duration": "N/A"}})
        self.assertIsNone(info.duration_s)

    def test_bit_depth(self):
        cases = [({"bits_per_raw_sample": "10", "pix_fmt": "yuv420p"}, 10),
                 ({"pix_fmt": "yuv420p10le"}, 10), ({"pix_fmt": "p010le"}, 10),
                 ({"pix_fmt": "yuv420p12be"}, 12), ({"pix_fmt": "yuv420p"}, 8),
                 ({"pix_fmt": "yuvj420p"}, 8), ({"pix_fmt": "weird"}, None),
                 ({"pix_fmt": None}, None)]
        for extra, expected in cases:
            with self.subTest(extra=extra):
                self.assertEqual(parse_ffprobe_json({"streams": [video_stream(**extra)]}).bit_depth,
                                 expected)

    def test_max_audio_channels(self):
        data = {"streams": [video_stream(),
                            {"codec_type": "audio", "codec_name": "aac", "channels": 2},
                            {"codec_type": "audio", "codec_name": "truehd", "channels": 8},
                            {"codec_type": "audio", "codec_name": "ac3", "channels": 8},
                            {"codec_type": "audio", "codec_name": "dts", "channels": "6"}]}
        info = parse_ffprobe_json(data)
        self.assertEqual((info.audio_codec, info.audio_channels), ("truehd", 8))
        self.assertEqual(parse_ffprobe_json({"streams": [video_stream()]}).audio_channels, None)

    def test_strings_for_numbers(self):
        info = parse_ffprobe_json({"streams": [video_stream(width="1280", height="720")],
                                   "format": {"bit_rate": "4000000", "duration": "10"}})
        self.assertEqual((info.width, info.height, info.tier, info.bit_rate), (1280, 720, 720, 4000000))

    def test_odd_shapes_never_raise(self):
        for data in (None, [], "x", 5, {}, {"streams": None}, {"streams": "x"},
                     {"streams": [None, 3, "x"]}, {"streams": [{"codec_type": "video"}]},
                     {"format": []}, {"streams": [video_stream(width=True, height=[1])]}):
            with self.subTest(data=data):
                info = parse_ffprobe_json(data)  # type: ignore[arg-type]
                self.assertIsInstance(info, ProbeInfo)
                self.assertFalse(info.ok)
        # a junk disposition is ignored; the stream itself is fine
        self.assertTrue(parse_ffprobe_json({"streams": [video_stream(disposition="x")]}).ok)

    def test_random_json_never_raises(self):
        rng = random.Random(99)
        values = [None, 0, -1, 1.5, "N/A", "", "abc", [], {}, True, "1920", "10le", "smpte2084"]
        keys = ["codec_type", "codec_name", "width", "height", "pix_fmt", "disposition",
                "duration", "bit_rate", "channels", "tags", "side_data_list", "color_transfer"]
        for _ in range(300):
            streams = []
            for _ in range(rng.randint(0, 4)):
                s = {k: rng.choice(values) for k in rng.sample(keys, rng.randint(0, len(keys)))}
                if rng.random() < 0.5:
                    s["codec_type"] = rng.choice(["video", "audio"])
                streams.append(s)
            fmt = {k: rng.choice(values) for k in ("duration", "bit_rate", "size", "format_name")}
            self.assertIsInstance(parse_ffprobe_json({"streams": streams, "format": fmt},
                                                     rng.choice([None, 0, -1, 1000])), ProbeInfo)


class ShortErrorTests(unittest.TestCase):
    def test_partial_download_err_fixture(self):
        stderr = fixture_text("partial_download.err")
        path = stderr.split(": Invalid data")[0]          # just a string; nothing is opened
        self.assertEqual(short_ffprobe_error(stderr, path), "Invalid data found when processing input")

    def test_prefers_the_path_line(self):
        stderr = "[mov,mp4 @ 0x1234abcd] moov atom not found\n/tmp/x.mp4: Invalid data found when processing input\n"
        self.assertEqual(short_ffprobe_error(stderr, "/tmp/x.mp4"), "Invalid data found when processing input")

    def test_drops_demuxer_prefix_and_shortens(self):
        stderr = fixture_text("mkv_hevc_2160p_hdr.err")
        self.assertEqual(short_ffprobe_error(stderr), "0x00 at pos 540801 (0x84081) invalid as first byte of an EBML number")
        self.assertEqual(len(short_ffprobe_error("x" * 1000, limit=50)), 50)
        self.assertIsNone(short_ffprobe_error(""))
        self.assertIsNone(short_ffprobe_error("\n  \n"))


# ---------------------------------------------------------------------------
# find_ffprobe
# ---------------------------------------------------------------------------

@unittest.skipIf(os.name == "nt", "uses POSIX permissions")
class FindFfprobeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.exe = os.path.join(self.tmp, "ffprobe")
        with open(self.exe, "w") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(self.exe, 0o755)

    def tearDown(self):
        self._tmp.cleanup()

    def test_explicit_file_and_folder(self):
        self.assertEqual(find_ffprobe(self.exe), os.path.abspath(self.exe))
        self.assertEqual(find_ffprobe(self.tmp), os.path.abspath(self.exe))

    def test_explicit_bad_path_returns_none(self):
        self.assertIsNone(find_ffprobe(os.path.join(self.tmp, "nope", "ffprobe")))
        plain = os.path.join(self.tmp, "plain")
        with open(plain, "w") as fh:
            fh.write("not executable")
        os.chmod(plain, 0o644)
        self.assertIsNone(find_ffprobe(plain))

    def test_env_var(self):
        with mock.patch.dict(os.environ, {"PLEXFIXER_FFPROBE": self.exe}):
            self.assertEqual(find_ffprobe(), os.path.abspath(self.exe))

    def test_path_then_common_locations(self):
        env = {k: v for k, v in os.environ.items() if k != "PLEXFIXER_FFPROBE"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(probe_mod.shutil, "which", return_value=self.exe):
            self.assertEqual(find_ffprobe(), os.path.abspath(self.exe))
        with mock.patch.dict(os.environ, {"PLEXFIXER_FFPROBE": "/no/such/ffprobe"}), \
                mock.patch.object(probe_mod.shutil, "which", return_value=None), \
                mock.patch.object(probe_mod, "_common_locations", return_value=["/no/such", self.exe]):
            self.assertEqual(find_ffprobe(), os.path.abspath(self.exe))
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(probe_mod.shutil, "which", return_value=None), \
                mock.patch.object(probe_mod, "_common_locations", return_value=[]):
            self.assertIsNone(find_ffprobe())

    def test_common_locations_listed(self):
        locs = probe_mod._common_locations()
        self.assertIn("/opt/homebrew/bin/ffprobe", locs)
        self.assertIn("/usr/local/bin/ffprobe", locs)


# ---------------------------------------------------------------------------
# ProbeCache
# ---------------------------------------------------------------------------

class ProbeCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.path = os.path.join(self.tmp, "cache", "probe_cache.json")
        self.info = parse_ffprobe_json(load_fixture("mp4_h264_720p.json"), file_size=730000000)

    def tearDown(self):
        self._tmp.cleanup()

    def test_put_get_save_reload(self):
        cache = ProbeCache(self.path)
        key = cache_key("/m/Kung Fu Panda 3 (2016)/k.mp4", 730000000, 1700000000.7)
        self.assertEqual(key, "/m/Kung Fu Panda 3 (2016)/k.mp4|730000000|1700000000")
        self.assertIsNone(cache.get(key))
        cache.put(key, self.info)
        self.assertEqual(cache.get(key), self.info)
        self.assertTrue(cache.dirty)
        self.assertTrue(cache.save())
        self.assertFalse(cache.dirty)
        again = ProbeCache(self.path)
        self.assertIsNone(again.load_error)
        self.assertEqual(len(again), 1)
        self.assertIn(key, again)
        self.assertEqual(again.get(key), self.info)

    def test_changed_size_or_mtime_is_a_miss(self):
        cache = ProbeCache(None)
        cache.put(cache_key("/m/a.mkv", 100, 5.0), self.info)
        self.assertIsNotNone(cache.get(cache_key("/m/a.mkv", 100, 5.9)))   # same whole second
        self.assertIsNone(cache.get(cache_key("/m/a.mkv", 101, 5.0)))
        self.assertIsNone(cache.get(cache_key("/m/a.mkv", 100, 6.0)))
        self.assertIsNone(cache.get(cache_key("/m/b.mkv", 100, 5.0)))

    def test_get_returns_a_copy(self):
        cache = ProbeCache(None)
        cache.put("k", self.info)
        got = cache.get("k")
        got.width = 1
        self.assertEqual(cache.get("k").width, 1280)
        self.info.width = 2
        self.assertEqual(cache.get("k").width, 1280)

    def test_atomic_save_leaves_no_temp_files(self):
        cache = ProbeCache(self.path)
        for i in range(250):
            cache.put(cache_key(f"/m/{i}.mkv", i, i), self.info)
        self.assertTrue(cache.save())
        self.assertTrue(cache.save())
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["probe_cache.json"])
        with open(self.path, encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual(doc["version"], 1)
        self.assertEqual(len(doc["entries"]), 250)

    def test_failed_save_cleans_up_and_keeps_old_file(self):
        cache = ProbeCache(self.path)
        cache.put("a", self.info)
        self.assertTrue(cache.save())
        with open(self.path, "rb") as fh:
            before = fh.read()
        cache.put("b", self.info)
        with mock.patch.object(probe_mod.os, "replace", side_effect=OSError(28, "No space left on device")):
            self.assertFalse(cache.save())
        self.assertIn("could not be saved", cache.save_error)
        self.assertTrue(cache.dirty)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["probe_cache.json"])
        with open(self.path, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_damaged_or_foreign_cache_file(self):
        os.makedirs(os.path.dirname(self.path))
        for content in ("{not json", "[1, 2]", '{"version": 99, "entries": {}}', '{"version": 1}'):
            with self.subTest(content=content):
                with open(self.path, "w", encoding="utf-8") as fh:
                    fh.write(content)
                cache = ProbeCache(self.path)
                self.assertEqual(len(cache), 0)
                self.assertIsNotNone(cache.load_error)
        cache.put("k", self.info)
        self.assertTrue(cache.save())
        self.assertEqual(len(ProbeCache(self.path)), 1)

    def test_bad_entries_and_unknown_fields(self):
        os.makedirs(os.path.dirname(self.path))
        entry = dataclasses.asdict(self.info)
        entry["future_field"] = "ignored"
        doc = {"version": 1, "entries": {"good": entry, "bad": {"width": 5}, "worse": [1]}}
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        cache = ProbeCache(self.path)
        self.assertEqual(cache.get("good"), self.info)
        self.assertIsNone(cache.get("bad"))
        self.assertIsNone(cache.get("worse"))

    def test_memory_only(self):
        cache = ProbeCache(None)
        cache.put("k", self.info)
        self.assertTrue(cache.save())
        self.assertEqual(os.listdir(self.tmp), [])

    def test_threaded_puts(self):
        cache = ProbeCache(self.path)

        def worker(n):
            for i in range(200):
                cache.put(f"{n}-{i}", self.info)
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(len(cache), 1600)
        self.assertTrue(cache.save())
        self.assertEqual(len(ProbeCache(self.path)), 1600)


# ---------------------------------------------------------------------------
# probe_file / probe_many with a fake ffprobe
# ---------------------------------------------------------------------------

class FakeProbeFileTests(FakeFfprobeMixin, unittest.TestCase):
    def test_reads_fixture_output_and_ignores_warnings(self):
        path = self.make_video("hp.mkv", stdout=fixture_text("mkv_hevc_2160p_hdr.json"),
                               stderr=fixture_text("mkv_hevc_2160p_hdr.err"))
        info = probe_file(path, self.fake, timeout_s=30)
        self.assertTrue(info.ok)
        self.assertEqual((info.width, info.height, info.tier_label), (3840, 1600, "4K"))

    def test_invalid_data_error_without_path(self):
        path = self.make_video("Example.mp4.part", stdout=fixture_text("partial_download.json"),
                               stderr="{path}: Invalid data found when processing input\n", exit_code=1)
        info = probe_file(path, self.fake, timeout_s=30)
        self.assertFalse(info.ok)
        self.assertEqual(info.error, "Invalid data found when processing input")

    def test_exit_code_without_message(self):
        path = self.make_video("x.mkv", stdout="", exit_code=3)
        self.assertEqual(probe_file(path, self.fake, timeout_s=30).error, "ffprobe failed (exit code 3)")

    def test_not_json(self):
        path = self.make_video("x.mkv", stdout="this is not json")
        self.assertEqual(probe_file(path, self.fake, timeout_s=30).error, probe_mod.ERR_NOT_JSON)

    def test_bit_rate_uses_file_size(self):
        path = self.make_video("x.mkv", stdout=json.dumps(
            {"streams": [video_stream()], "format": {"duration": "100"}}))
        self.assertEqual(probe_file(path, self.fake, timeout_s=30, file_size=125_000_000).bit_rate,
                         10_000_000)

    def test_timeout_kills_ffprobe(self):
        path = self.make_video("slow.mkv", stdout=fixture_stdout(1920, 800), sleep=30, pid=True)
        start = time.monotonic()
        info = probe_file(path, self.fake, timeout_s=1)
        elapsed = time.monotonic() - start
        self.assertFalse(info.ok)
        self.assertIn("timeout", info.error)
        self.assertLess(elapsed, 10)
        pidfile = path + ".pid"
        if os.path.exists(pidfile):
            with open(pidfile) as fh:
                pid = int(fh.read().strip())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_missing_program(self):
        info = probe_file(os.path.join(self.tmp, "a.mkv"), os.path.join(self.tmp, "no-ffprobe"))
        self.assertFalse(info.ok)
        self.assertTrue(info.error.startswith("could not run ffprobe"))
        info = probe_file(os.path.join(self.tmp, "a.mkv"), None)  # type: ignore[arg-type]
        self.assertFalse(info.ok)


class FakeProbeManyTests(FakeFfprobeMixin, unittest.TestCase):
    def make_jobs(self, n):
        jobs = []
        for i in range(n):
            w, h = [(3840, 1600), (1920, 800), (1280, 544), (704, 384)][i % 4]
            path = self.make_video(f"movie{i:02d}.mkv", stdout=fixture_stdout(w, h))
            jobs.append((path, 1000 + i, 1700000000.0 + i))
        return jobs

    def test_progress_cache_and_call_counts(self):
        jobs = self.make_jobs(12)
        bad = os.path.join(self.tmp, "broken.mkv")
        with open(bad, "wb") as fh:
            fh.write(os.urandom(64))
        jobs.append((bad, 64, 1700000100.0))
        jobs.append(jobs[0])                                    # duplicate path: probed once
        cache_path = os.path.join(self.tmp, "reports", ".cache", "probe_cache.json")
        seen = []
        results = probe_many(jobs, self.fake, workers=4, timeout_s=30,
                             cache=ProbeCache(cache_path), progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(seen, [(i, 13) for i in range(1, 14)])
        self.assertEqual(self.calls(), 13)
        self.assertEqual(list(results), [j[0] for j in jobs[:13]])      # job order, no duplicate
        self.assertEqual([results[j[0]].tier for j in jobs[:4]], [2160, 1080, 720, 480])
        self.assertEqual(results[bad].error, "Invalid data found when processing input")
        self.assertTrue(os.path.exists(cache_path))
        self.assertEqual(os.listdir(os.path.dirname(cache_path)), ["probe_cache.json"])

        # second run with a cache re-loaded from disk: no ffprobe calls at all
        seen2 = []
        again = probe_many(jobs, self.fake, workers=4, timeout_s=30,
                           cache=ProbeCache(cache_path), progress=lambda d, t: seen2.append((d, t)))
        self.assertEqual(self.calls(), 13)
        self.assertEqual(seen2, [(i, 13) for i in range(1, 14)])
        self.assertEqual(again, results)

        # a changed mtime means that one file is probed again
        changed = list(jobs[:13])
        changed[5] = (changed[5][0], changed[5][1], changed[5][2] + 60)
        probe_many(changed, self.fake, workers=4, timeout_s=30, cache=ProbeCache(cache_path))
        self.assertEqual(self.calls(), 14)

    def test_without_cache_or_progress(self):
        jobs = self.make_jobs(5)
        results = probe_many(jobs, self.fake, workers=2, timeout_s=30)
        self.assertEqual(len(results), 5)
        self.assertTrue(all(r.ok for r in results.values()))
        self.assertEqual(probe_many([], self.fake), {})

    def test_timeouts_are_not_cached(self):
        slow = self.make_video("slow.mkv", stdout=fixture_stdout(1920, 800), sleep=30, pid=True)
        jobs = [(slow, 10, 1.0)] + self.make_jobs(2)
        cache_path = os.path.join(self.tmp, "c.json")
        results = probe_many(jobs, self.fake, workers=4, timeout_s=1, cache=ProbeCache(cache_path))
        self.assertIn("timeout", results[slow].error)
        cache = ProbeCache(cache_path)
        self.assertEqual(len(cache), 2)
        self.assertIsNone(cache.get(cache_key(slow, 10, 1.0)))

    def test_ctrl_c_cancels_pending_work_and_saves(self):
        jobs = []
        for i in range(20):
            jobs.append((self.make_video(f"m{i:02d}.mkv", stdout=fixture_stdout(1920, 800), sleep=0.3),
                         i, float(i)))
        cache_path = os.path.join(self.tmp, "c.json")
        cache = ProbeCache(cache_path)

        def stop(done, total):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            probe_many(jobs, self.fake, workers=2, timeout_s=30, cache=cache, progress=stop)
        _wait_for_ffprobe_threads()
        self.assertLess(self.calls(), 10)
        self.assertGreaterEqual(len(ProbeCache(cache_path)), 1)


# ---------------------------------------------------------------------------
# probe_file / probe_many with real ffmpeg clips
# ---------------------------------------------------------------------------

@unittest.skipIf(FFMPEG is None or REAL_FFPROBE is None, "ffmpeg/ffprobe not installed")
class RealClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = cls._tmp.name
        cls.clips = {}
        for name, size in (("clip720.mp4", "1280x544"), ("clip240.mkv", "426x240"),
                           ("clip1080.mkv", "1920x800")):
            path = os.path.join(tmp, name)
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                            f"testsrc=size={size}:rate=24", "-t", "1", "-pix_fmt", "yuv420p", path],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=True)
            cls.clips[name] = path
        cover = os.path.join(tmp, "cover.png")
        art = os.path.join(tmp, "with cover art.mp4")
        made = subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:size=100x150",
                               "-frames:v", "1", cover], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=120)
        if made.returncode == 0:
            made = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", cover, "-i", cls.clips["clip720.mp4"],
                                   "-map", "0", "-map", "1:v", "-c", "copy", "-disposition:v:0",
                                   "attached_pic", art], stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=120)
        cls.art = art if made.returncode == 0 else None
        cls.corrupt = os.path.join(tmp, "corrupt.mkv")
        with open(cls.corrupt, "wb") as fh:
            fh.write(random.Random(1).randbytes(200_000) if hasattr(random.Random, "randbytes")
                     else os.urandom(200_000))
        with open(cls.clips["clip720.mp4"], "rb") as fh:
            data = fh.read()
        cls.part = os.path.join(tmp, "clip720.mp4.part")
        with open(cls.part, "wb") as fh:
            fh.write(data[: len(data) // 2])                   # moov atom is at the end: lost

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_tiers(self):
        expected = {"clip720.mp4": (1280, 544, 720), "clip240.mkv": (426, 240, 240),
                    "clip1080.mkv": (1920, 800, 1080)}
        for name, (w, h, tier) in expected.items():
            with self.subTest(name=name):
                info = probe_file(self.clips[name], REAL_FFPROBE, timeout_s=60,
                                  file_size=os.path.getsize(self.clips[name]))
                self.assertTrue(info.ok, info.error)
                self.assertEqual((info.width, info.height, info.tier), (w, h, tier))
                self.assertGreater(info.duration_s, 0.5)
                self.assertGreater(info.bit_rate, 0)
                self.assertEqual(info.bit_depth, 8)

    def test_cover_art_stream_is_ignored(self):
        if self.art is None:
            self.skipTest("this ffmpeg could not add cover art")
        info = probe_file(self.art, REAL_FFPROBE, timeout_s=60)
        self.assertTrue(info.ok, info.error)
        self.assertEqual((info.width, info.height, info.tier_label), (1280, 544, "720p"))

    def test_corrupt_and_truncated(self):
        for path in (self.corrupt, self.part):
            with self.subTest(path=os.path.basename(path)):
                info = probe_file(path, REAL_FFPROBE, timeout_s=60)
                self.assertFalse(info.ok)
                self.assertTrue(info.error)
                self.assertNotIn(self._tmp.name, info.error)
        self.assertEqual(probe_file(self.part, REAL_FFPROBE).error,
                         "Invalid data found when processing input")

    def test_missing_file(self):
        info = probe_file(os.path.join(self._tmp.name, "gone.mkv"), REAL_FFPROBE, timeout_s=60)
        self.assertFalse(info.ok)
        self.assertIn("No such file", info.error)

    def test_probe_many_real(self):
        paths = sorted(self.clips.values()) + [self.corrupt, self.part]
        jobs = [(p, os.path.getsize(p), os.path.getmtime(p)) for p in paths]
        seen = []
        cache = ProbeCache(None)
        results = probe_many(jobs, REAL_FFPROBE, workers=4, timeout_s=60, cache=cache,
                             progress=lambda d, t: seen.append(d))
        self.assertEqual(list(results), paths)
        self.assertEqual(seen, [1, 2, 3, 4, 5])
        self.assertEqual(sorted(r.tier for r in results.values() if r.ok), [240, 720, 1080])
        self.assertEqual(sum(1 for r in results.values() if not r.ok), 2)
        self.assertEqual(len(cache), 5)       # lasting failures are cached too


# ---------------------------------------------------------------------------
# Real library listing (shape only; nothing on the share is touched)
# ---------------------------------------------------------------------------

class RealListingStatsTests(unittest.TestCase):
    def test_probe_jobs_from_real_listing(self):
        if not os.path.exists(REAL_LISTING):
            self.skipTest("private real listing not present")
        by_ext, parts, piped, jobs = {}, 0, 0, []
        with open(REAL_LISTING, encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                relpath, size, mtime = line.rstrip("\n").rsplit("\t", 2)
                low = relpath.lower()
                if relpath.endswith("/"):
                    continue
                if any(low.endswith(ext) for ext in PARTIAL_EXTS):
                    parts += 1
                    continue
                ext = os.path.splitext(low)[1]
                if ext in VIDEO_EXTS and not low.startswith(".deletedbytmm/"):
                    by_ext[ext] = by_ext.get(ext, 0) + 1
                    piped += "|" in relpath
                    jobs.append(("/listing/" + relpath, int(size), float(mtime)))
        keys = {cache_key(*j) for j in jobs}
        self.assertEqual(len(keys), len(jobs))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "probe_cache.json")
            cache = ProbeCache(path)
            info = parse_ffprobe_json(load_fixture("mkv_hevc_2160p_hdr.json"))
            start = time.monotonic()
            for key in keys:
                cache.put(key, info)
            self.assertTrue(cache.save())
            reloaded = ProbeCache(path)
            elapsed = time.monotonic() - start
            self.assertEqual(len(reloaded), len(keys))
            size_kb = os.path.getsize(path) / 1024
        top = ", ".join(f"{e} {n}" for e, n in sorted(by_ext.items(), key=lambda kv: (-kv[1], kv[0])))
        print(f"\n[real listing] {len(jobs)} video files to probe ({top}); {parts} unfinished "
              f"downloads skipped; {piped} paths contain '|'; cache of all of them: "
              f"{size_kb:.0f} KB, save+reload {elapsed:.2f} s; at 0.03-0.5 s per file with 8 "
              f"threads a first scan takes about {len(jobs) * 0.03 / 8:.0f}-{len(jobs) * 0.5 / 8:.0f} s")
        self.assertGreater(len(jobs), 1500)


if __name__ == "__main__":
    unittest.main()
