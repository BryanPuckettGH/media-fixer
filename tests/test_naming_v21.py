"""Naming fixes for 2.1: a library that is already tidy must plan NOTHING.

The hard rule first: a movie or TV library in Plex Fixer's default (Plex) tidy naming,
rescanned, plans no moves, renames or clean-up. Then the fixes behind it:

1. dotted initialisms in TV show names ("S.W.A.T. (2017)" never drifts to "S.W.A. T"),
2. names whose accents are spelled decomposed (NFD, as a Mac lists them) are not renamed,
3. an all-lowercase name already in "Title (Year)" shape keeps its case ("black-ish"),
5. Jellyfin / Emby / Kodi keep all editions and versions of a movie in one folder,
6. ".default" in a subtitle name stays for Jellyfin and Emby (Plex output unchanged),
7. .DS_Store alone never makes a plan (it is cleaned up only along with other changes).
(4, case-only renames in the tidy-up, is in test_tidy_case_rename.py.)
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest

from plexfixer import apply as apply_mod
from plexfixer import names
from plexfixer import tidy as tidy_mod
from plexfixer.models import Settings
from plexfixer.tv import parse as P

from tests.test_apply import make_plan, quiet, write

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NFD_POKEMON = unicodedata.normalize("NFD", "Pokémon")
CHANGES = ("move", "to_holding", "mkdir")


def load_plan(report):
    with open(os.path.join(report, "plan.json"), encoding="utf-8") as fh:
        return json.load(fh)


def changes(plan):
    return [(o["op"], o.get("status"), o.get("src"), o.get("dst"))
            for o in plan["operations"] if o["op"] in CHANGES]


def listing(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        for n in dirnames + filenames:
            out.append(os.path.relpath(os.path.join(dirpath, n), root))
    return sorted(out)


# ---------------------------------------------------------------------------
# 1. TV show names with dotted initialisms reach a fixpoint
# ---------------------------------------------------------------------------

class InitialismFixpoint(unittest.TestCase):
    NAMES = ["S.W.A.T. (2017)", "Agents of S.H.I.E.L.D.", "Agents of S.H.I.E.L.D. (2013)",
             "The Man from U.N.C.L.E. (1964)", "House M.D. (2004)", "House M.D.",
             # written by older versions: kept as they are, never split further
             "S.W.A.T (2017)", "S.W.A. T (2017)"]

    def label(self, text):
        title, year, _ids = P.clean_show_text(text)
        return P.show_label(title, year)

    def test_parse_label_parse_is_a_fixpoint(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                once = self.label(name)
                self.assertEqual(once, name)
                self.assertEqual(self.label(once), once)

    def test_episode_files_keep_the_show_name(self):
        cases = {
            "S.W.A.T. (2017) - s01e01 - Pilot [1080p].mkv": ("S.W.A.T.", 2017),
            "Agents of S.H.I.E.L.D. (2013) - s01e01 - Pilot.mkv": ("Agents of S.H.I.E.L.D.", 2013),
            "House M.D. (2004) - s02e03 - Humpty Dumpty.mkv": ("House M.D.", 2004),
            "S.W.A.T.2017.S01E01.720p.WEB.x264-GRP.mkv": ("S.W.A.T.", 2017),
        }
        for name, want in cases.items():
            with self.subTest(name=name):
                ep = P.parse_episode_name(name)
                self.assertEqual((ep.show_title, ep.show_year), want)

    def test_scene_name_reaches_a_fixpoint_too(self):
        ep = P.parse_episode_name("S.W.A.T.2017.S01E01.720p.WEB.x264-GRP.mkv")
        label = P.show_label(ep.show_title, ep.show_year)
        self.assertEqual(label, "S.W.A.T. (2017)")
        self.assertEqual(self.label(label), label)

    def test_episode_title_ending_in_an_initialism(self):
        ep = P.parse_episode_name("Show (2010) - s01e01 - Welcome to the U.S.A. [1080p].mkv")
        self.assertEqual(ep.title, "Welcome to the U.S.A.")


# ---------------------------------------------------------------------------
# 3. letter case of names already in tidy shape
# ---------------------------------------------------------------------------

class LowercaseTitles(unittest.TestCase):
    def test_tidy_shape_keeps_its_case(self):
        for name, want in [("black-ish (2014)", "black-ish"),
                           ("black-ish (2014) [1080p]", "black-ish"),
                           ("eXistenZ (1999) [720p]", "eXistenZ"),
                           ("black-ish (2014) - 4K", "black-ish"),
                           ("black-ish (2014) 1080p", "black-ish")]:
            with self.subTest(name=name):
                self.assertEqual(names.parse_name(name).title, want)

    def test_scene_names_are_still_recased(self):
        for name, want in [("the.sisterhood.of.the.traveling.pants.2.2008.1080p",
                            "The Sisterhood of the Traveling Pants 2"),
                           ("the matrix 1999 1080p bluray", "The Matrix"),
                           ("the matrix (1999) 1080p bluray x264-grp", "The Matrix"),
                           ("the.matrix.(1999).1080p", "The Matrix"),
                           ("the_matrix (1999)", "The Matrix"),
                           ("HARRY POTTER COMPLETE SAGA", "Harry Potter Complete Saga")]:
            with self.subTest(name=name):
                self.assertEqual(names.parse_name(name).title, want)

    def test_tv_tidy_episode_title_keeps_its_case(self):
        ep = P.parse_episode_name("black-ish (2014) - s01e01 - pilot [1080p].mkv")
        self.assertEqual((ep.show_title, ep.title), ("black-ish", "pilot"))
        ep = P.parse_episode_name("show.s01e01.the.pilot.720p.mkv")
        self.assertEqual(ep.title, "The Pilot")


# ---------------------------------------------------------------------------
# The hard rule: a tidy MOVIE library plans nothing
# ---------------------------------------------------------------------------

TIDY_MOVIES = [
    "Alien (1979) [1080p]/Alien (1979) [1080p].mkv",
    "Alien (1979) [1080p]/Alien (1979) [1080p].en.srt",
    "Alien (1979) [1080p]/Alien (1979) [1080p].en.forced.srt",
    "Alien (1979) [1080p]/.DS_Store",
    "black-ish (2014) [1080p]/black-ish (2014) [1080p].mkv",
    "black-ish (2014) [1080p]/.DS_Store",
    NFD_POKEMON + " Detective Pikachu (2019) [1080p]/" + NFD_POKEMON
    + " Detective Pikachu (2019) [1080p].mkv",
    "Amélie (2001) [720p]/Amélie (2001) [720p].mkv",
    "The Man from U.N.C.L.E. (2015) [1080p]/The Man from U.N.C.L.E. (2015) [1080p].mkv",
    "S.W.A.T. (2003) [1080p]/S.W.A.T. (2003) [1080p].mkv",
    "(500) Days of Summer (2009) [720p]/(500) Days of Summer (2009) [720p].mkv",
    "Blade Runner (1982) {edition-Director's Cut} [1080p]/"
    "Blade Runner (1982) {edition-Director's Cut} [1080p].mkv",
    "Heat (1995) [1080p]/Heat (1995) [1080p].mkv",
    ".DS_Store",
]

MESSY_MOVIES = [
    "Heat.1995.1080p.BluRay.x264-GRP/Heat.1995.1080p.BluRay.x264-GRP.mkv",
    "Heat.1995.1080p.BluRay.x264-GRP/RARBG.txt",
    "Heat.1995.1080p.BluRay.x264-GRP/.DS_Store",
    "Heat.1995.1080p.BluRay.x264-GRP/Subs/English.srt",
    "the.sisterhood.of.the.traveling.pants.2.2008.720p/"
    "the.sisterhood.of.the.traveling.pants.2.2008.720p.mkv",
    "S.W.A.T.2003.1080p.BluRay/S.W.A.T.2003.1080p.BluRay.mkv",
    "Amélie (2001) 720p/Amélie (2001) 720p.mkv",
    "black-ish (2014) 1080p/black-ish (2014) 1080p.mkv",
    "The Man from U.N.C.L.E. 2015 1080p/The.Man.from.U.N.C.L.E.2015.1080p.mkv",
    ".DS_Store",
]


class _MovieLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-v21-")
        self.lib = os.path.join(self.tmp, "share", "Movies")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, files):
        for rel in files:
            write(os.path.join(self.lib, *rel.split("/")), b"v" * 2000)

    def plan(self, name, settings=None):
        report = os.path.join(self.tmp, name)
        holding = make_plan(self.lib, report, settings=settings)
        return report, holding, load_plan(report)


class TidyMovieLibraryPlansNothing(_MovieLibrary):
    def test_hand_made_tidy_library(self):
        self.build(TIDY_MOVIES)
        _r, _h, plan = self.plan("r1")
        self.assertEqual(changes(plan), [])

    def test_hand_made_tidy_library_through_the_command_line(self):
        """The real scan command (names only, no ffprobe): no changes, no clean-up counted."""
        self.build(TIDY_MOVIES)
        out = os.path.join(self.tmp, "cli")
        env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1",
                   PLEXFIXER_HOME=os.path.join(self.tmp, "home"))
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer", "scan", self.lib,
                               "--no-probe", "--no-open", "--no-fixes", "--quiet", "--out", out,
                               "--cache-dir", os.path.join(self.tmp, "cache")],
                              cwd=PROJECT, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        plan = load_plan(out)
        self.assertEqual(changes(plan), [])
        s = plan["summary"]
        self.assertEqual((s["junk_files"], s["cleanup_files"], s["free_auto_bytes"],
                          s["folders_to_tidy"]), (0, 0, 0, 0))

    def test_engine_made_tidy_library(self):
        """messy -> clean-up -> tidy-up with the engine -> a new scan plans nothing."""
        self.build(MESSY_MOVIES)
        r1, holding, plan = self.plan("r1")
        self.assertTrue(changes(plan))
        code = apply_mod.apply_plan(r1, yes=True, out=quiet()[1])
        self.assertEqual(code, 0)
        r2, _h, _p = self.plan("r2")
        code = tidy_mod.tidy_plan(r2, yes=True, out=quiet()[1])
        self.assertEqual(code, 0)
        _r3, _h, plan = self.plan("r3")
        self.assertEqual(changes(plan), [])
        found = listing(self.lib)
        for want in ["S.W.A.T. (2003) [1080p]/S.W.A.T. (2003) [1080p].mkv",
                     "The Man from U.N.C.L.E. (2015) [1080p]",
                     "black-ish (2014) [1080p]/black-ish (2014) [1080p].mkv",
                     "The Sisterhood of the Traveling Pants 2 (2008) [720p]",
                     "Heat (1995) [1080p]/Heat (1995) [1080p].en.srt"]:
            self.assertIn(want, found)
        # and once more, for "run it again and nothing changes"
        _r4, _h, plan = self.plan("r4")
        self.assertEqual(changes(plan), [])

    def test_ds_store_goes_along_with_other_changes(self):
        self.build(MESSY_MOVIES)
        _r, _h, plan = self.plan("r1")
        held = {o["src"] for o in plan["operations"] if o["op"] == "to_holding"}
        self.assertIn("Heat.1995.1080p.BluRay.x264-GRP/.DS_Store", held)
        self.assertIn(".DS_Store", held)      # movie folders at the top are renamed

    def test_ds_store_in_a_tidy_folder_is_left_alone(self):
        self.build(TIDY_MOVIES + ["Heat (1995) [1080p]/RARBG.txt"])
        _r, _h, plan = self.plan("r1")
        held = {o["src"] for o in plan["operations"] if o["op"] == "to_holding"}
        self.assertEqual(held, {"Heat (1995) [1080p]/RARBG.txt"})


# ---------------------------------------------------------------------------
# 5 + 6. Jellyfin / Emby / Kodi: editions in one folder, ".default" subtitles
# ---------------------------------------------------------------------------

EDITIONS = [
    "Blade Runner (1982) {edition-Director's Cut} [1080p]/"
    "Blade Runner (1982) {edition-Director's Cut} [1080p].mkv",
    "Blade Runner 1982 Final Cut 2160p/Blade.Runner.1982.Final.Cut.2160p.UHD.mkv",
    "Movie (2010) [1080p]/Movie (2010) [1080p].mkv",
    "Movie (2010) [1080p]/Movie (2010) [1080p].default.en.srt",
]


class OtherServers(_MovieLibrary):
    def moves(self, plan):
        return {o["src"]: o["dst"] for o in plan["operations"] if o["op"] == "move"}

    def test_plex_output_is_unchanged(self):
        self.build(EDITIONS)
        _r, _h, plan = self.plan("r1")
        moves = self.moves(plan)
        self.assertEqual(moves["Blade Runner 1982 Final Cut 2160p/Blade.Runner.1982.Final.Cut."
                               "2160p.UHD.mkv"],
                         "Blade Runner (1982) {edition-Final Cut} [4K]/"
                         "Blade Runner (1982) {edition-Final Cut} [4K].mkv")
        self.assertEqual(moves["Movie (2010) [1080p]/Movie (2010) [1080p].default.en.srt"],
                         "Movie (2010) [1080p]/Movie (2010) [1080p].en.srt")

    def check_one_folder(self, target, default_kept):
        self.build(EDITIONS)
        _r, _h, plan = self.plan("r1", Settings(target=target))
        moves = self.moves(plan)
        self.assertEqual(moves["Blade Runner (1982) {edition-Director's Cut} [1080p]/"
                               "Blade Runner (1982) {edition-Director's Cut} [1080p].mkv"],
                         "Blade Runner (1982)/Blade Runner (1982) - Director's Cut [1080p].mkv")
        self.assertEqual(moves["Blade Runner 1982 Final Cut 2160p/Blade.Runner.1982.Final.Cut."
                               "2160p.UHD.mkv"],
                         "Blade Runner (1982)/Blade Runner (1982) - Final Cut [4K].mkv")
        sub = "Movie (2010) [1080p]/Movie (2010) [1080p].default.en.srt"
        if default_kept:
            self.assertEqual(moves[sub], "Movie (2010) [1080p]/Movie (2010) [1080p].en.default.srt")
        else:
            self.assertEqual(moves[sub], "Movie (2010) [1080p]/Movie (2010) [1080p].en.srt")
        # do it, then a new scan for the same server plans nothing
        _r, _h, _p = self.plan("r2", Settings(target=target))
        self.assertEqual(tidy_mod.tidy_plan(os.path.join(self.tmp, "r2"), yes=True,
                                            out=quiet()[1]), 0)
        _r, _h, plan = self.plan("r3", Settings(target=target))
        self.assertEqual(changes(plan), [])

    def test_jellyfin(self):
        self.check_one_folder("jellyfin", True)

    def test_emby(self):
        self.check_one_folder("emby", True)

    def test_kodi(self):
        self.check_one_folder("kodi", False)

    def test_versions_share_a_folder_without_a_quality_tag(self):
        self.build(["Heat (1995) 2160p/Heat (1995) 2160p.mkv",
                    "Heat (1995) 1080p/Heat (1995) 1080p.mkv"])
        settings = Settings(target="jellyfin", keep_1080p_with_4k=True)
        report = os.path.join(self.tmp, "r1")
        make_plan(self.lib, report, settings=settings)
        plan = load_plan(report)
        dsts = sorted(o["dst"] for o in plan["operations"] if o["op"] == "move")
        self.assertEqual(len(dsts), 2)
        self.assertEqual(len({d.split("/")[0] for d in dsts}), 1)
        for dst in dsts:
            folder, name = dst.split("/")
            self.assertTrue(name.startswith(folder + " - "), dst)
            self.assertNotIn("[", folder)

    def test_one_edition_alone_keeps_its_quality_folder(self):
        self.build(["Alien (1979) 1080p/Alien (1979) 1080p.mkv"])
        _r, _h, plan = self.plan("r1", Settings(target="jellyfin"))
        self.assertEqual(self.moves(plan)["Alien (1979) 1080p/Alien (1979) 1080p.mkv"],
                         "Alien (1979) [1080p]/Alien (1979) [1080p].mkv")

    def test_subtitle_default_word(self):
        self.assertTrue(names.subtitle_is_default("Movie.default.en.srt"))
        self.assertTrue(names.subtitle_is_default("Movie.en.default.forced.srt"))
        self.assertFalse(names.subtitle_is_default("Default (2014).en.srt"))
        self.assertFalse(names.subtitle_is_default("Movie.en.srt"))


# ---------------------------------------------------------------------------
# The hard rule for TV (and NFD names, 2.)
# ---------------------------------------------------------------------------

TIDY_TV = [
    "S.W.A.T. (2017)/Season 01/S.W.A.T. (2017) - s01e01 - Pilot [1080p].mkv",
    "S.W.A.T. (2017)/Season 01/S.W.A.T. (2017) - s01e01 - Pilot [1080p].en.srt",
    "S.W.A.T. (2017)/Season 01/.DS_Store",
    "Agents of S.H.I.E.L.D. (2013)/Season 01/Agents of S.H.I.E.L.D. (2013) - s01e01 - Pilot.mkv",
    "The Man from U.N.C.L.E. (1964)/Season 01/The Man from U.N.C.L.E. (1964) - s01e01 - "
    "The Vulcan Affair.mkv",
    "House M.D. (2004)/Season 02/House M.D. (2004) - s02e03 - Humpty Dumpty [720p].mkv",
    "black-ish (2014)/Season 01/black-ish (2014) - s01e01 - pilot [1080p].mkv",
    NFD_POKEMON + " Horizons (2023)/Season 01/" + NFD_POKEMON
    + " Horizons (2023) - s01e01 - Pilot [1080p].mkv",
    "Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e01 - Pilot [1080p].mkv",
    "Breaking Bad (2008)/.DS_Store",
]

# What 2.0.2 made of such shows (the dot dropped, then split): these stay as they are too.
OLD_ENGINE_TV = [
    "S.W.A.T (2017)/Season 01/S.W.A.T (2017) - s01e01 - Pilot [1080p].mkv",
    "Agents of S.H.I.E.L. D (2013)/Season 01/Agents of S.H.I.E.L. D (2013) - s01e01 - Pilot.mkv",
    "House M.D (2004)/Season 02/House M.D (2004) - s02e03 - Humpty Dumpty [720p].mkv",
    "The Man from U.N.C.L.E (1964)/Season 01/The Man from U.N.C.L.E (1964) - s01e01 - "
    "The Vulcan Affair.mkv",
    "Black-Ish (2014)/Season 01/Black-Ish (2014) - s01e01 - Pilot [1080p].mkv",
]

MESSY_TV = [
    "S.W.A.T.2017.S01E01.720p.WEB.x264-GRP.mkv",
    "Agents of S.H.I.E.L.D. (2013)/Season 1/Agents.of.S.H.I.E.L.D.S01E02.0-8-4.720p.mkv",
    "house.m.d.s02e03.humpty.dumpty.720p.mkv",
    "black-ish (2014)/Season 1/black-ish (2014) - S01E02 - The Talk.mkv",
    NFD_POKEMON + " Horizons (2023)/Season 1/" + NFD_POKEMON + " Horizons S01E02.mkv",
]


class TidyTvLibraryPlansNothing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-v21-tv-")
        self.lib = os.path.join(self.tmp, "TV Shows")
        self.env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1",
                        PLEXFIXER_HOME=os.path.join(self.tmp, "home"))
        self.n = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, files):
        for rel in files:
            write(os.path.join(self.lib, *rel.split("/")), b"e" * 500)

    def run_tv(self, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.tv"] + list(args),
                              cwd=PROJECT, env=self.env, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def scan(self):
        self.n += 1
        out = os.path.join(self.tmp, "r{}".format(self.n))
        self.run_tv("scan", self.lib, "--no-probe", "--out", out,
                    "--cache-dir", os.path.join(self.tmp, "cache"))
        with open(glob.glob(os.path.join(out, "*plan*.json"))[0], encoding="utf-8") as fh:
            return out, json.load(fh)

    def test_hand_made_tidy_library(self):
        self.build(TIDY_TV)
        _out, plan = self.scan()
        self.assertEqual(changes(plan), [])

    def test_library_tidied_by_the_old_engine(self):
        self.build(OLD_ENGINE_TV)
        _out, plan = self.scan()
        self.assertEqual(changes(plan), [])

    def test_engine_made_tidy_library(self):
        self.build(MESSY_TV)
        out, plan = self.scan()
        self.assertTrue(changes(plan))
        self.run_tv("apply", out, "--yes")
        out, plan = self.scan()
        if changes(plan):           # the engine may need a second pass for some moves
            self.run_tv("apply", out, "--yes")
            out, plan = self.scan()
        self.assertEqual(changes(plan), [])
        found = [unicodedata.normalize("NFC", p) for p in listing(self.lib)]
        self.assertIn("S.W.A.T. (2017)", found)
        self.assertIn("Agents of S.H.I.E.L.D. (2013)", found)
        self.assertTrue(any(p.startswith("black-ish (2014)/Season 01/black-ish (2014) - s01e02")
                            for p in found), found)
        _out, plan = self.scan()
        self.assertEqual(changes(plan), [])


if __name__ == "__main__":
    unittest.main()
