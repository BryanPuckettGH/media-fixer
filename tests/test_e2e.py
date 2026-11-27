"""End-to-end tests: the whole program on a small real library, and a dry run on the real listing.

a) RealLibraryTests (skipped when ffmpeg/ffprobe are missing): builds a small movie
   library in a TemporaryDirectory with tiny ffmpeg clips named like the real
   library, snapshots every file and folder, runs
   ``python3 -m plexfixer scan <lib> --out <dir> --no-open --workers 4`` in a
   subprocess (twice, the second time from the probe cache) and checks that the
   library is byte-for-byte unchanged and that the plan says the right things.

   Deviation from "1 s clips": a 1-second clip of a few KB looks like a sample to
   decide.py (smaller than 50 MB and shorter than 20 minutes), which would hide
   everything else. So every clip is a full movie length (a few frames spread
   over 90+ minutes, the same length for copies of one movie and matching the
   .nfo runtime), and then padded with zero bytes to more than 50 MB. The
   padding is a sparse file: it takes no disk space and hashes in milliseconds.

b) RealListingDryRunTests (skipped when the private listing is missing): the
   real library's file listing through scan -> fake probes from the names ->
   identify -> decide -> organize -> report, with a printed stats block.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(PROJECT, "tests", "fixtures")
NFO_DIR = os.path.join(FIXTURES, "nfo")
REAL_LISTING = os.path.join(FIXTURES, "private", "real_listing.tsv")

FFMPEG = shutil.which("ffmpeg") or next(
    (p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if os.path.isfile(p)), None)

if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from plexfixer import probe as probe_mod  # noqa: E402

FFPROBE = probe_mod.find_ffprobe()

MB = 1024 * 1024
PAD_BASE = 52 * MB      # above Settings.tiny_video_bytes (50 MiB)

KFP3_NFO = "Kung_Fu_Panda_3_(2016)_720p.nfo"
HP_NFO = "Harry.Potter.And.The.Deathly.Hallows.Part.1.2010.2160p.4K.BluRay.x265.10bit.HDR.AAC5.1-_YTS.MX_.nfo"
MAVERICK_NFO = "Top_Gun_-_Maverick_-_IMAX_(2022)_2160p.nfo"
ALIEN_NFO = "Alien_(1979)_1080p.nfo"
DEADPOOL_NFO = "Deadpool_2_Super_Duper_Cut_(2018)_1080p.nfo"
ANGRY_NFO = "12.Angry.Men.1957.2160p.4K.BluRay.x265.10bit.AAC5.1-_YTS.MX_.nfo"

# A hand-made tinyMediaManager-style .nfo, so Top Gun (1986) and Top Gun: Maverick
# share a set (the real library's .nfo files have these <set> names).
TOP_GUN_NFO = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<movie>
  <title>Top Gun</title>
  <originaltitle>Top Gun</originaltitle>
  <year>1986</year>
  <runtime>110</runtime>
  <uniqueid default="true" type="imdb">tt0092099</uniqueid>
  <uniqueid default="false" type="tmdb">744</uniqueid>
  <id>tt0092099</id>
  <tmdbid>744</tmdbid>
  <set>
    <name>Top Gun Collection</name>
    <overview/>
  </set>
  <edition>NONE</edition>
</movie>
"""

HP1 = ("Harry Potter /Harry Potter And The Deathly Hallows Part 1 (2010) [2160p] [4K] [BluRay] "
       "[HDR] [5.1] [YTS.MX]")
HP1_STEM = "Harry.Potter.And.The.Deathly.Hallows.Part.1.2010.2160p.4K.BluRay.x265.10bit.HDR.AAC5.1-[YTS.MX]"
WILD = "Wild.Things.1998.1080p.BluRay.x264.AAC5.1-[YTS.MX]"
ANGRY = "12 Angry Men (1957) [2160p] [4K] [BluRay] [5.1] [YTS.MX]"
ANGRY_STEM = "12.Angry.Men.1957.2160p.4K.BluRay.x265.10bit.AAC5.1-[YTS.MX]"

# (relpath, picture size, length in seconds). Copies of one movie have the same length.
VIDEOS = (
    ("Kung Fu Panda (2008) 720p/Kung Fu Panda (2008) 720p.mkv", "1280x544", 5520),
    ("Kung Fu Panda 2 (2011) 720p/Kung Fu Panda 2 (2011) 720p.mkv", "1280x544", 5400),
    ("Kung Fu Panda 3 (2016) 1080p/Kung Fu Panda 3 (2016) 1080p.mkv", "1920x800", 5700),
    ("Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p.mp4", "1280x544", 5700),
    ("Top Gun (1986) 2160p/Top Gun (1986) 2160p.mkv", "3840x1600", 6600),
    ("Top Gun (1986) 1080p/Top.Gun.1986.1080p.BluRay.x264-[YTS.MX].mkv", "1920x800", 6600),
    ("Top Gun (1986) 720p/Top Gun (1986) 720p.mkv", "1280x544", 6600),
    ("Top Gun - Maverick - IMAX (2022) 2160p/Top Gun - Maverick - IMAX (2022) 2160p.mkv",
     "3840x1600", 7860),
    ("Night of the Living Dead (1968) 240p/Night of the Living Dead (1968) 240p.mkv", "426x240", 5760),
    ("Alien (1979) 1080p/Alien (1979) 1080p.mkv", "1920x800", 7020),
    ("Deadpool 2 Super Duper Cut (2018) 1080p/Deadpool 2 Super Duper Cut (2018) 1080p.mkv",
     "1920x800", 7980),
    ("Deadpool 2 (2018) 720p/Deadpool 2 (2018) 720p.mkv", "1280x544", 7140),
    ("The Thing (1982) DVDRip/The Thing (1982) DVDRip.avi", "704x384", 6540),
    (WILD + "/" + WILD + ".mp4", "1920x800", 6480),
    (HP1 + "/" + HP1_STEM + ".mkv", "3840x1600", 8760),
    (ANGRY + "/" + ANGRY_STEM + ".mkv", "3840x1600", 5820),
    ("X-Men/X-Men.2000.1080p.mkv", "1920x800", 6240),
    ("X-Men/x.men.days.of.future.past.2014.720p.mkv", "1280x544", 7920),
)

# Small companion files: relpath -> bytes (or the name of an .nfo fixture to copy).
SMALL_FILES = {
    "Kung Fu Panda 3 (2016) 1080p/Kung Fu Panda 3 (2016) 1080p.nfo": KFP3_NFO,
    "Kung Fu Panda 3 (2016) 1080p/Kung Fu Panda 3 (2016) 1080p-poster.jpg": b"\xff\xd8poster-1080",
    "Kung Fu Panda 3 (2016) 1080p/Kung Fu Panda 3 (2016) 1080p-fanart.jpg": b"\xff\xd8fanart-1080",
    "Kung Fu Panda 3 (2016) 1080p/movieset-poster.jpg": b"\xff\xd8set-poster",
    "Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p.nfo": KFP3_NFO,
    "Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p-poster.jpg": b"\xff\xd8poster-720",
    "Top Gun (1986) 2160p/Top Gun (1986) 2160p.nfo": TOP_GUN_NFO,
    "Top Gun (1986) 2160p/Top Gun (1986) 2160p-clearlogo.png": b"\x89PNGlogo",
    "Top Gun (1986) 1080p/www.YTS.MX.jpg": b"\xff\xd8yts advert",
    "Top Gun (1986) 1080p/YTSProxies.com.txt": b"proxies",
    "Top Gun - Maverick - IMAX (2022) 2160p/Top Gun - Maverick - IMAX (2022) 2160p.nfo": MAVERICK_NFO,
    "Alien (1979) 1080p/Alien (1979) 1080p.nfo": ALIEN_NFO,
    "Alien (1979) 1080p/Alien (1979) 1080p-sample.avi": None,     # a real (short) clip, below
    "Deadpool 2 Super Duper Cut (2018) 1080p/Deadpool 2 Super Duper Cut (2018) 1080p.nfo":
        DEADPOOL_NFO,
    WILD + "/www.YTS.MX.jpg": b"\xff\xd8yts advert",
    WILD + "/YTSYifyUP123 (TOR).txt": b"tor",
    WILD + "/.DS_Store": b"\x00\x00\x00\x01Bud1",
    WILD + "/Subs/2_English.srt": b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n",
    HP1 + "/" + HP1_STEM + ".nfo": HP_NFO,
    HP1 + "/" + HP1_STEM + "-poster.jpg": b"\xff\xd8hp poster",
    "Harry Potter /.DS_Store": b"\x00\x00\x00\x01Bud1",
    ANGRY + "/" + ANGRY_STEM + ".nfo": ANGRY_NFO,
    ".DS_Store": b"\x00\x00\x00\x01Bud1",
    "Pending Files/X (2020)/X.mp4.part": b"\x00" * 4096,
    ".deletedByTMM/Old (2001)/old.mkv": b"\x1aE\xdf\xa3" + b"\x00" * 8192,
}
EMPTY_DIRS = ("Get Hard",)


# ---------------------------------------------------------------------------
# Building and snapshotting the test library
# ---------------------------------------------------------------------------

def _ffmpeg(args, timeout=120):
    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y"] + args, stdin=subprocess.DEVNULL,
                   capture_output=True, timeout=timeout, check=True)


def make_clip(path: str, size: str, seconds: int, pad_to: int) -> None:
    """A movie-length clip with a handful of frames, padded with zeros (sparse) to pad_to bytes."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _ffmpeg(["-f", "lavfi", "-i", "testsrc=size={}:rate=1/300".format(size), "-t", str(seconds),
             "-pix_fmt", "yuv420p", path])
    with open(path, "r+b") as fh:
        fh.truncate(pad_to)


def build_library(root: str) -> None:
    """Create the test movie library under root."""
    for index, (rel, size, seconds) in enumerate(VIDEOS):
        make_clip(os.path.join(root, *rel.split("/")), size, seconds, PAD_BASE + index * MB)
    for rel, content in SMALL_FILES.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if content is None:                      # the short sample clip
            _ffmpeg(["-f", "lavfi", "-i", "testsrc=size=640x272:rate=10", "-t", "1",
                     "-pix_fmt", "yuv420p", path])
            continue
        if isinstance(content, str):
            with open(os.path.join(NFO_DIR, content), "rb") as fh:
                content = fh.read()
        with open(path, "wb") as fh:
            fh.write(content)
    for rel in EMPTY_DIRS:
        os.makedirs(os.path.join(root, rel), exist_ok=True)


def snapshot(root: str):
    """{relpath: (size, mtime_ns, sha1)} for files and a set of folder relpaths."""
    files, dirs = {}, set()
    for folder, subdirs, names in os.walk(root, followlinks=False):
        rel_folder = os.path.relpath(folder, root)
        for name in subdirs:
            dirs.add(os.path.normpath(os.path.join(rel_folder, name)))
        for name in names:
            path = os.path.join(folder, name)
            st = os.lstat(path)
            digest = hashlib.sha1()
            with open(path, "rb") as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(block)
            files[os.path.normpath(os.path.join(rel_folder, name))] = (
                st.st_size, st.st_mtime_ns, digest.hexdigest())
    return files, dirs


def run_cli(args, env_extra=None, timeout=300):
    """Run python -m plexfixer in a subprocess from the project folder."""
    env = dict(os.environ)
    env.pop("PLEXFIXER_DEBUG", None)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "plexfixer"] + list(args), cwd=PROJECT, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout)


# ---------------------------------------------------------------------------
# a) the whole program on a real (tiny) library
# ---------------------------------------------------------------------------

@unittest.skipIf(FFMPEG is None or FFPROBE is None, "ffmpeg/ffprobe not installed")
class RealLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="plexfixer-e2e-")
        base = cls._tmp.name
        cls.lib = os.path.join(base, "Movies")
        cls.out1 = os.path.join(base, "report one")
        cls.out2 = os.path.join(base, "report two")
        cls.cache = os.path.join(base, "cache")
        os.makedirs(cls.lib)
        started = time.monotonic()
        build_library(cls.lib)
        cls.build_s = time.monotonic() - started
        cls.before = snapshot(cls.lib)
        env = {"PLEXFIXER_CACHE_DIR": cls.cache}
        # --no-fixes: the user's own fixes.json (for the real library) must not change this test library
        cls.run1 = run_cli(["scan", cls.lib, "--out", cls.out1, "--no-open", "--workers", "4",
                            "--no-fixes"], env)
        cls.after1 = snapshot(cls.lib)
        cls.run2 = run_cli(["scan", cls.lib, "--out", cls.out2, "--no-open", "--workers", "4",
                            "--no-fixes"], env)
        cls.after2 = snapshot(cls.lib)
        cls.out3 = os.path.join(base, "report three")
        cls.run3 = run_cli(["scan", cls.lib, "--out", cls.out3, "--no-open", "--quiet",
                            "--keep-1080p-with-4k", "--min-quality", "720", "--no-fixes"], env)
        cls.after3 = snapshot(cls.lib)
        cls.plan = None
        plan_path = os.path.join(cls.out1, "plan.json")
        if os.path.isfile(plan_path):
            with open(plan_path, encoding="utf-8") as fh:
                cls.plan = json.load(fh)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def require_plan(self):
        self.assertEqual(self.run1.returncode, 0, self.run1.stderr + self.run1.stdout)
        self.assertIsNotNone(self.plan, "plan.json was not written")
        return self.plan

    def unit_id(self, folder):
        ids = [u["id"] for u in self.plan["scan"]["units"] if u["folder_relpath"] == folder]
        self.assertEqual(len(ids), 1, "expected one unit in {!r}, found {}".format(folder, ids))
        return ids[0]

    def group_of(self, unit_id, kind="duplicate"):
        found = [g for g in self.plan["groups"]
                 if g["kind"] == kind and any(m["unit_id"] == unit_id for m in g["members"])]
        return found

    def layout_of(self, unit_id):
        items = [i for i in self.plan["layout"] if i["unit_id"] == unit_id]
        return items[0] if items else None

    # -- safety -----------------------------------------------------------

    def test_library_is_unchanged(self):
        self.assertEqual(self.after1, self.before, "the first scan changed the library")
        self.assertEqual(self.after2, self.before, "the second scan changed the library")
        self.assertEqual(self.after3, self.before, "the third scan changed the library")

    def test_runs_succeed_and_write_three_files(self):
        for run, out in ((self.run1, self.out1), (self.run2, self.out2)):
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            self.assertEqual(sorted(os.listdir(out)), ["duplicates.csv", "plan.json", "report.html"])
            self.assertIn("Nothing in your movie folder was changed", run.stdout)
            self.assertIn("report.html", run.stdout)
        print("\n[e2e] library built in {:.1f} s; first scan output:\n{}{}".format(
            self.build_s, self.run1.stderr, self.run1.stdout))

    def test_holding_dir_and_root(self):
        plan = self.require_plan()
        self.assertEqual(plan["root"], os.path.realpath(self.lib))
        self.assertEqual(plan["holding_dir"],
                         os.path.join(os.path.dirname(os.path.realpath(self.lib)), "_Plex Fixer Holding"))
        self.assertFalse(os.path.exists(plan["holding_dir"]), "the holding folder must not be created")

    def test_probe_cache_is_used_the_second_time(self):
        self.require_plan()
        self.assertTrue(os.path.isfile(os.path.join(self.cache, "probe_cache.json")))
        with open(os.path.join(self.out2, "plan.json"), encoding="utf-8") as fh:
            second = json.load(fh)
        probe = second["summary"]["probe"]
        self.assertEqual(probe["files"], len(VIDEOS))
        self.assertEqual(probe["from_cache"], len(VIDEOS))
        self.assertIn("remembered from an earlier scan", self.run2.stderr)

    def test_every_movie_was_probed(self):
        plan = self.require_plan()
        units = plan["scan"]["units"]
        self.assertEqual(len(units), len(VIDEOS))
        for unit in units:
            with self.subTest(unit=unit["id"]):
                self.assertTrue(unit["probe"] and unit["probe"]["ok"], unit["probe"])
                self.assertGreater(unit["probe"]["duration_s"], 5000)

    # -- duplicates ---------------------------------------------------------

    def test_kung_fu_panda_3_keeps_the_1080p_copy(self):
        plan = self.require_plan()
        keep = self.unit_id("Kung Fu Panda 3 (2016) 1080p")
        drop = self.unit_id("Kung Fu Panda 3 (2016) 720p")
        groups = self.group_of(keep)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["keeper_id"], keep)
        self.assertEqual(group["status"], "auto", group)
        actions = {m["unit_id"]: m["action"] for m in group["members"]}
        self.assertEqual(actions, {keep: "keep", drop: "remove"})
        self.assertTrue(group["identity_key"].startswith("imdb:"))
        self.assertGreater(group["reclaim_bytes"], PAD_BASE)

    def test_kung_fu_panda_movies_are_never_grouped_together(self):
        plan = self.require_plan()
        kfp = {self.unit_id("Kung Fu Panda (2008) 720p"), self.unit_id("Kung Fu Panda 2 (2011) 720p"),
               self.unit_id("Kung Fu Panda 3 (2016) 1080p")}
        for group in plan["groups"]:
            members = {m["unit_id"] for m in group["members"]}
            self.assertLessEqual(len(members & kfp), 1, group["group_id"])

    def test_top_gun_keeps_the_4k_copy_and_asks_about_1080p(self):
        plan = self.require_plan()
        uhd = self.unit_id("Top Gun (1986) 2160p")
        full_hd = self.unit_id("Top Gun (1986) 1080p")
        hd = self.unit_id("Top Gun (1986) 720p")
        groups = self.group_of(uhd)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["keeper_id"], uhd)
        self.assertIn("4k_and_1080p", group["flags"])
        self.assertEqual(group["status"], "review")
        actions = {m["unit_id"]: m["action"] for m in group["members"]}
        self.assertEqual(actions, {uhd: "keep", full_hd: "remove", hd: "remove"})
        maverick = self.unit_id("Top Gun - Maverick - IMAX (2022) 2160p")
        self.assertEqual(self.group_of(maverick), [])

    def test_editions_are_not_duplicates(self):
        plan = self.require_plan()
        cut = self.unit_id("Deadpool 2 Super Duper Cut (2018) 1080p")
        normal = self.unit_id("Deadpool 2 (2018) 720p")
        for group in plan["groups"]:
            if group["kind"] != "duplicate":
                continue
            removed = {m["unit_id"] for m in group["members"] if m["action"] == "remove"}
            self.assertNotIn(cut, removed)
            self.assertNotIn(normal, removed)

    def test_keep_1080p_with_4k_makes_plex_versions(self):
        self.assertEqual(self.run3.returncode, 0, self.run3.stderr + self.run3.stdout)
        self.assertEqual(self.run3.stdout.strip().splitlines(),
                         ["Report: " + os.path.join(self.out3, "report.html")])
        with open(os.path.join(self.out3, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertTrue(plan["settings"]["keep_1080p_with_4k"])
        self.assertEqual(plan["settings"]["min_tier"], 720)
        group = next(g for g in plan["groups"] if g["kind"] == "duplicate"
                     and any(m["unit_id"] == "Top Gun (1986) 2160p/Top Gun (1986) 2160p.mkv"
                             for m in g["members"]))
        actions = sorted((m["unit_id"].split("/")[0], m["action"]) for m in group["members"])
        self.assertEqual(actions, [("Top Gun (1986) 1080p", "keep"), ("Top Gun (1986) 2160p", "keep"),
                                   ("Top Gun (1986) 720p", "remove")])
        item = next(i for i in plan["layout"] if i["unit_id"].startswith("Top Gun (1986) 2160p/"))
        # the folder carries the best copy's tag; each version's file says its own quality
        self.assertEqual(item["target_folder"], "Top Gun/Top Gun (1986) [4K]")
        names = sorted(n for i in plan["layout"] if i["target_folder"] == "Top Gun/Top Gun (1986) [4K]"
                       for n in i["target_video_names"])
        self.assertEqual(names, ["Top Gun (1986) - 1080p.mkv", "Top Gun (1986) - 4K.mkv"])
        # with --min-quality 720 the DVD rip (480p) is very low quality too
        low = {f["unit_id"].split("/")[0] for f in plan["quality_flags"]
               if f["problem"] == "very_low_resolution"}
        self.assertIn("The Thing (1982) DVDRip", low)

    # -- quality ------------------------------------------------------------

    def test_240p_movie_is_flagged(self):
        plan = self.require_plan()
        uid = self.unit_id("Night of the Living Dead (1968) 240p")
        flags = [f for f in plan["quality_flags"] if f["unit_id"] == uid]
        self.assertEqual([f["problem"] for f in flags], ["very_low_resolution"])
        self.assertEqual(flags[0]["suggested_action"], "replace")
        sd = self.unit_id("The Thing (1982) DVDRip")
        self.assertEqual([f for f in plan["quality_flags"] if f["unit_id"] == sd], [])
        problems = {f["problem"] for f in plan["quality_flags"]}
        self.assertNotIn("suspected_sample", problems)
        self.assertNotIn("tiny_video", problems)

    def test_4k_scope_picture_counts_as_4k(self):
        plan = self.require_plan()
        uid = self.unit_id(ANGRY)
        unit = next(u for u in plan["scan"]["units"] if u["id"] == uid)
        self.assertEqual((unit["probe"]["width"], unit["probe"]["height"]), (3840, 1600))
        self.assertEqual(unit["probe"]["tier_label"], "4K")

    # -- clean-up -----------------------------------------------------------

    def test_junk_and_sample_go_to_holding(self):
        plan = self.require_plan()
        held = {op["src"]: op for op in plan["operations"] if op["op"] == "to_holding"}
        for rel in (WILD + "/www.YTS.MX.jpg", WILD + "/YTSYifyUP123 (TOR).txt", WILD + "/.DS_Store",
                    ".DS_Store", "Harry Potter /.DS_Store"):
            with self.subTest(rel=rel):
                self.assertIn(rel, held)
                self.assertEqual(held[rel]["category"], "junk")
                self.assertEqual(held[rel]["status"], "auto")
        sample = held.get("Alien (1979) 1080p/Alien (1979) 1080p-sample.avi")
        self.assertIsNotNone(sample)
        self.assertEqual(sample["category"], "sample")

    def test_left_alone_folders_are_reported(self):
        plan = self.require_plan()
        scan = plan["scan"]
        skipped = {d["relpath"]: d for d in scan["skipped_dirs"]}
        self.assertIn(".deletedByTMM", skipped)
        self.assertEqual(skipped[".deletedByTMM"]["file_count"], 1)
        self.assertIn("Pending Files", skipped)
        self.assertIn("Get Hard", scan["empty_dirs"])
        for op in plan["operations"]:
            for path in (op["src"] or "", op["dst"] or ""):
                self.assertFalse(path.startswith((".deletedByTMM", "Pending Files")), op)
        with open(os.path.join(self.out1, "report.html"), encoding="utf-8") as fh:
            page = fh.read()
        self.assertIn(".deletedByTMM", page)
        self.assertIn("Pending Files", page)

    # -- layout -------------------------------------------------------------

    def test_scene_names_are_cleaned(self):
        plan = self.require_plan()
        item = self.layout_of(self.unit_id(WILD))
        self.assertEqual(item["target_folder"], "Wild Things (1998) [1080p]")
        self.assertEqual(item["target_video_names"], ["Wild Things (1998) [1080p].mp4"])
        moves = {op["src"]: op["dst"] for op in plan["operations"] if op["op"] == "move"}
        self.assertEqual(moves.get(WILD + "/Subs/2_English.srt"),
                         "Wild Things (1998) [1080p]/Wild Things (1998) [1080p].en.srt")
        for target in (i["target_folder"] for i in plan["layout"]):
            self.assertNotIn("YTS", target)
            # the only resolution left in a name is the quality tag at the end
            self.assertNotIn("1080p", re.sub(r" \[[^\]]*\]$", "", target), target)

    def test_artwork_gets_standard_names(self):
        plan = self.require_plan()
        moves = {op["src"]: op["dst"] for op in plan["operations"] if op["op"] == "move"}
        src = "Kung Fu Panda 3 (2016) 1080p/Kung Fu Panda 3 (2016) 1080p-poster.jpg"
        self.assertEqual(moves.get(src), "Kung Fu Panda 3 (2016) [1080p]/poster.jpg")

    def test_x_men_collection_folder(self):
        plan = self.require_plan()
        units = [u["id"] for u in plan["scan"]["units"] if u["folder_relpath"] == "X-Men"]
        self.assertEqual(len(units), 2)
        targets = sorted(self.layout_of(uid)["target_folder"] for uid in units)
        # Without an .nfo the title comes from "x.men.days.of.future.past", so it reads
        # "X Men ..."; with the tinyMediaManager .nfo it would be "X-Men - Days of ...".
        self.assertEqual(targets, ["X-Men/X Men Days of Future Past (2014) [720p]",
                                   "X-Men/X-Men (2000) [1080p]"])
        self.assertEqual(sorted(plan["collections"]["X-Men"]), sorted(units))
        moves = {op["src"]: op["dst"] for op in plan["operations"] if op["op"] == "move"}
        self.assertEqual(moves.get("X-Men/X-Men.2000.1080p.mkv"),
                         "X-Men/X-Men (2000) [1080p]/X-Men (2000) [1080p].mkv")

    def test_top_gun_collection_folder(self):
        plan = self.require_plan()
        self.assertIn("Top Gun", plan["collections"])
        self.assertEqual(self.layout_of(self.unit_id("Top Gun (1986) 2160p"))["target_folder"],
                         "Top Gun/Top Gun (1986) [4K]")
        self.assertEqual(
            self.layout_of(self.unit_id("Top Gun - Maverick - IMAX (2022) 2160p"))["target_folder"],
            "Top Gun/Top Gun - Maverick (2022) {edition-IMAX} [4K]")

    def test_harry_potter_container(self):
        plan = self.require_plan()
        item = self.layout_of(self.unit_id(HP1))
        # the test clip has no HDR data, so the video check says plain 4K (the "HDR" in the name is ignored)
        self.assertIn(item["target_folder"], (
            "Harry Potter/Harry Potter and the Deathly Hallows - Part 1 (2010) [4K]",
            "Harry Potter and the Deathly Hallows - Part 1 (2010) [4K]"))

    def test_csv_has_one_row_per_member(self):
        plan = self.require_plan()
        with open(os.path.join(self.out1, "duplicates.csv"), encoding="utf-8") as fh:
            rows = fh.read().splitlines()
        self.assertTrue(rows[0].startswith("group,title,year,edition,action"))
        self.assertEqual(len(rows) - 1, sum(len(g["members"]) for g in plan["groups"]))


# ---------------------------------------------------------------------------
# b) dry run on the real library's listing
# ---------------------------------------------------------------------------

_FAKE_TIERS = {"2160p": (3840, 2160, 2160, "4K"), "1080p": (1920, 1080, 1080, "1080p"),
               "720p": (1280, 720, 720, "720p")}
_SAMPLE_WORDS = ("X-Men", "X Men", "Transformers", "Top Gun", "Kung Fu Panda", "Harry Potter")


def fake_probe(unit):
    """A ProbeInfo made up from the quality in the unit's names (no file is read)."""
    from plexfixer.models import ProbeInfo
    quality = None
    for parsed in (unit.parsed_file, unit.parsed_folder):
        if parsed is not None and parsed.quality:
            quality = parsed.quality
            break
    if quality in _FAKE_TIERS:
        width, height, tier, label = _FAKE_TIERS[quality]
        return ProbeInfo(ok=True, width=width, height=height, tier=tier, tier_label=label)
    return ProbeInfo(ok=False, error="not probed")


# The six real .nfo fixtures and where they sit in the real library.
_LISTING_NFOS = {
    ANGRY + "/" + ANGRY_STEM + ".nfo": ANGRY_NFO,
    "Alien (1979) 1080p/Alien (1979) 1080p.nfo": ALIEN_NFO,
    "Deadpool 2 Super Duper Cut (2018) 1080p/Deadpool 2 Super Duper Cut (2018) 1080p.nfo": DEADPOOL_NFO,
    HP1 + "/" + HP1_STEM + ".nfo": HP_NFO,
    "Kung Fu Panda 3 (2016) 720p/Kung Fu Panda 3 (2016) 720p.nfo": KFP3_NFO,
    "Top Gun - Maverick - IMAX (2022) 2160p/Top Gun - Maverick - IMAX (2022) 2160p.nfo": MAVERICK_NFO,
}


def listing_nfo_contents():
    """{listing relpath: bytes} so the dry run can read the six real .nfo files."""
    out = {}
    for rel, fixture in _LISTING_NFOS.items():
        with open(os.path.join(NFO_DIR, fixture), "rb") as fh:
            out[rel] = fh.read()
    return out


def _gb(num_bytes):
    return "{:.1f} GB".format(num_bytes / 1e9)


@unittest.skipUnless(os.path.isfile(REAL_LISTING), "private real listing not present")
class RealListingDryRunTests(unittest.TestCase):
    def test_dry_run_on_the_real_listing(self):
        from plexfixer import cli, decide, fsview, identify, organize, report, scan
        from plexfixer.models import Plan, Settings

        started = time.monotonic()
        fs = fsview.ListingFS.from_tsv(REAL_LISTING, root="/listing/Movies",
                                       contents=listing_nfo_contents())
        settings = Settings()
        result = scan.scan_library(fs, settings)
        for unit in result.units:
            unit.probe = fake_probe(unit)
        identities = identify.identify_units(result.units)
        groups, flags = decide.decide(result.units, identities, settings)
        layout, operations, collections = organize.plan_layout(result, identities, groups, flags,
                                                               settings)
        lookup = identify.needs_lookup(result.units, identities)
        plan = Plan(root=result.root, created_at="2026-11-07T19:00:00-05:00", settings=settings,
                    holding_dir="/listing/_Plex Fixer Holding", scan=result, identities=identities,
                    groups=groups, quality_flags=flags, layout=layout, operations=operations,
                    collections=collections, needs_lookup=lookup)
        plan.summary = cli.build_summary(plan, {"probed": False})
        with tempfile.TemporaryDirectory(prefix="plexfixer-dry-") as out:
            paths = report.write_report(plan, out)
            sizes = {k: os.path.getsize(p) for k, p in paths.items()}
            with open(paths["json"], encoding="utf-8") as fh:
                self.assertEqual(len(json.load(fh)["scan"]["units"]), len(result.units))
        elapsed = time.monotonic() - started

        # sanity checks
        units = {u.id: u for u in result.units}
        removed = {m.unit_id for g in groups for m in g.members if m.action == "remove"}
        self.assertGreater(len(units), 1800)
        self.assertEqual(set(identities), set(units))
        self.assertEqual(len(layout), len(units) - len(removed))
        self.assertTrue(all(g.keeper_id not in removed for g in groups if g.kind == "duplicate"))
        self.assertLess(len(removed), len(units) // 4)
        self.assertGreater(len(operations), 1000)
        self.assertLess(elapsed, 60)
        targets = [i.target_folder.casefold() for i in layout]
        self.assertEqual(len(targets), len(set(targets)), "two movies got the same folder")
        existing = listing_dirs(REAL_LISTING)
        check_operations(self, operations, existing)

        # The same plan with "keep the 1080p copy next to a 4K copy": kept copies with
        # different identity keys (name-only next to .nfo) must share one folder.
        keep_both = Settings(keep_1080p_with_4k=True)
        groups2, flags2 = decide.decide(result.units, identities, keep_both)
        layout2, operations2, _c2 = organize.plan_layout(result, identities, groups2, flags2, keep_both)
        check_operations(self, operations2, existing)
        kept_twice = [g for g in groups2 if g.kind == "duplicate"
                      and sum(m.action == "keep" for m in g.members) > 1]
        self.assertGreater(len(kept_twice), 50)
        folder_of = {i.unit_id: i.target_folder for i in layout2}
        for group in kept_twice:
            kept = [m.unit_id for m in group.members if m.action == "keep"]
            same_edition = {identities[u].edition for u in kept}
            if len(same_edition) == 1:
                self.assertEqual(len({folder_of[u] for u in kept}), 1, group.group_id)

        print("\n" + stats_block(plan, sizes, elapsed))
        print("with --keep-1080p-with-4k: {:,} movies keep two versions in one folder, "
              "{:,} operations".format(len(kept_twice), len(operations2)))


def listing_dirs(path):
    """Every folder of the listing (case-folded), including the library root ""."""
    out = {""}
    with open(path, encoding="utf-8") as fh:
        next(fh, None)
        for line in fh:
            rel = line.rsplit("\t", 2)[0].strip("/")
            parts = rel.split("/")
            keep = len(parts) if line.rsplit("\t", 2)[0].endswith("/") else len(parts) - 1
            for i in range(1, keep + 1):
                out.add("/".join(parts[:i]).casefold())
    return out


def check_operations(tc, operations, existing_dirs):
    """Plan sanity: unique sources and destinations, and every move lands in a known folder."""
    srcs = [o.src for o in operations if o.src is not None]
    tc.assertEqual(len(srcs), len(set(srcs)), "two operations share a source")
    library_dsts = [o.dst.casefold() for o in operations if o.op in ("move", "mkdir")]
    tc.assertEqual(len(library_dsts), len(set(library_dsts)), "two operations share a destination")
    made = set()
    for op in operations:
        if op.op == "mkdir":
            parent = op.dst.rsplit("/", 1)[0].casefold() if "/" in op.dst else ""
            tc.assertTrue(parent in existing_dirs or parent in made, op)
            made.add(op.dst.casefold())
        elif op.op == "move":
            parent = op.dst.rsplit("/", 1)[0].casefold() if "/" in op.dst else ""
            tc.assertTrue(parent in existing_dirs or parent in made, op)


def stats_block(plan, sizes, elapsed):
    """The plain-text stats of a dry run (also returned to the integrator)."""
    s = plan.summary
    lines = ["=== Real listing dry run (names only + the 6 real .nfo fixtures; fake probes from the "
             "names; no durations) ==="]
    lines.append("units: {:,}  files: {:,}  size: {}  time: {:.1f} s  report: {}".format(
        len(plan.scan.units), plan.scan.total_files, _gb(plan.scan.total_bytes), elapsed,
        ", ".join("{} {:,} KB".format(k, v // 1000) for k, v in sorted(sizes.items()))))
    by_src = collections.Counter((i.source, i.confidence) for i in plan.identities.values())
    lines.append("identities by source/confidence: " + ", ".join(
        "{}/{} {:,}".format(a, b, n) for (a, b), n in sorted(by_src.items())))
    dups = [g for g in plan.groups if g.kind == "duplicate"]
    possibles = [g for g in plan.groups if g.kind == "possible"]
    lines.append("duplicate groups: {:,} (auto {:,}, review {:,}); possible: {:,}".format(
        len(dups), sum(g.status == "auto" for g in dups), sum(g.status != "auto" for g in dups),
        len(possibles)))
    group_flags = collections.Counter(f for g in dups for f in g.flags)
    lines.append("group flags: " + ", ".join("{} {:,}".format(k, v) for k, v in sorted(group_flags.items())))
    lines.append("reclaimable: auto {}, review {} (duplicates {}, clean-up {})".format(
        _gb(s["free_auto_bytes"]), _gb(s["free_review_bytes"]), _gb(s["duplicate_bytes"]),
        _gb(s["cleanup_bytes"])))
    qf = collections.Counter((f.problem, f.suggested_action) for f in plan.quality_flags)
    lines.append("quality flags: " + (", ".join("{}/{} {:,}".format(a, b, n) for (a, b), n in sorted(qf.items()))
                                     or "none") +
                 "  (unreadable = fake 'not probed' probes of names without a resolution)")
    biggest = sorted(plan.collections.items(), key=lambda kv: (-len(kv[1]), kv[0].casefold()))[:25]
    lines.append("collections: {:,}: {}".format(len(plan.collections), ", ".join(
        "{} ({})".format(k, len(v)) for k, v in biggest) or "none"))
    lines.append("layout: {:,} kept movies, {:,} changed, {:,} unchanged, {:,} missing some artwork".format(
        len(plan.layout), sum(i.changed for i in plan.layout), sum(not i.changed for i in plan.layout),
        sum(bool(i.missing_art) for i in plan.layout)))
    ops = collections.Counter((o.op, o.category, o.status) for o in plan.operations)
    lines.append("operations: {:,}".format(len(plan.operations)))
    for (op, cat, status), n in sorted(ops.items()):
        lines.append("  {:<15} {:<10} {:<7} {:>7,}".format(op, cat, status, n))
    lines.append("needs online lookup: {:,}".format(len(plan.needs_lookup)))
    lines.append("sample before -> after:")
    for item in sample_items(plan.layout, 25):
        lines.append("  {!r} -> {!r}".format(item.current_folder, item.target_folder))
    return "\n".join(lines)


def sample_items(layout, count):
    """Layout items for the stats: the series the user named first, then other renames."""
    chosen, seen = [], set()
    for word in _SAMPLE_WORDS:
        for item in layout:
            if word.casefold() in item.current_folder.casefold() and item.unit_id not in seen:
                chosen.append(item)
                seen.add(item.unit_id)
                if sum(word.casefold() in i.current_folder.casefold() for i in chosen) >= 3:
                    break
    for item in layout:
        if len(chosen) >= count:
            break
        if item.changed and item.unit_id not in seen and item.current_folder.count(".") > 3:
            chosen.append(item)
            seen.add(item.unit_id)
    return chosen[:count]


if __name__ == "__main__":
    unittest.main()
