"""Regression tests: id tags in folder names for Jellyfin, Emby and Kodi (2.1 QA).

20  Jellyfin/Emby: a folder shared by several editions of one movie keeps its
    "[imdbid-...]" tag on the next run, so a tidied library plans nothing more.
21  A library that 2.0.2 already tidied for Jellyfin/Emby/Kodi (one folder per
    edition, quality in the folder name) is merged into one folder per movie in ONE
    run; the run after that plans nothing. CHANGELOG.md says so.
22  Kodi and generic: an id tag the user already had in the folder name stays (in
    the syntax it was written in), so a rescan of the tidied library still knows the
    movie's IMDb/TMDB id (Write Info Files needs it). No id is ever added.
Plex plans are unchanged.

Everything runs in memory (fsview.ListingFS); nothing on disk is read or written.
Run: python3 -B -m unittest tests.test_engine_naming_ids -v
"""
from __future__ import annotations

import os
import unittest

from plexfixer import identify, scan
from plexfixer.fsview import ListingFS
from plexfixer.models import Settings
from tests.test_naming_fixes_organize import (apply_in_memory, listing, plan_files, plan_rows,
                                              second_plan_steps, steps)

GB = 1024 ** 3
V = 4 * GB
V4K = 20 * GB

# A messy pair of editions of one movie, both tagged with the IMDb id.
MESSY_PAIR = [
    ("Blade Runner 1982 Final Cut 1080p {imdb-tt0083658}/Blade.Runner.1982.Final.Cut.1080p.mkv", V),
    ("Blade Runner (1982) {imdb-tt0083658}/Blade Runner (1982) {imdb-tt0083658}.mkv", V + 1),
]
MESSY_PAIR_BRACKETS = [
    ("Blade Runner (1982) [imdbid-tt0083658] {edition-Final Cut}/"
     "Blade Runner (1982) {edition-Final Cut}.mkv", V),
    ("Blade Runner (1982) [imdbid-tt0083658]/Blade Runner (1982).mkv", V + 1),
]
# The source folder already holds both editions (the tidy Jellyfin layout).
GLADIATOR = [
    ("Gladiator (2000) [imdbid-tt0172495]/Gladiator (2000).mkv", V),
    ("Gladiator (2000) [imdbid-tt0172495]/Gladiator (2000) - Extended.mkv", V + 1),
]
# What 2.0.2 made of a messy library for Jellyfin and Emby (its planner, run in memory).
TIDY_202_JELLYFIN = [
    ("Blade Runner (1982) [1080p]/Blade Runner (1982) [1080p].mkv", V),
    ("Blade Runner (1982) [4K]/Blade Runner (1982) [4K] - Final Cut.mkv", V4K),
    ("Gladiator (2000) [1080p]/Gladiator (2000) [1080p] - Extended.mkv", V + 1),
    ("Gladiator (2000) [imdbid-tt0172495]/Gladiator (2000).mkv", V),
    ("Heat (1995) [1080p]/Heat (1995) [1080p].mkv", V),
]
TIDY_202_KODI = [
    ("Blade Runner (1982) [1080p]/Blade Runner (1982) [1080p].mkv", V),
    ("Blade Runner (1982) [4K]/Blade Runner (1982) [4K] - Final Cut.mkv", V4K),
    ("Gladiator (2000) [1080p]/Gladiator (2000) [1080p] - Extended.mkv", V + 1),
    ("Gladiator (2000)/Gladiator (2000).mkv", V),
    ("Heat (1995) [1080p]/Heat (1995) [1080p].mkv", V),
]
TIDY_202_PLEX = [
    ("Blade Runner (1982) [1080p]/Blade Runner (1982) [1080p].mkv", V),
    ("Blade Runner (1982) {edition-Final Cut} [4K]/"
     "Blade Runner (1982) {edition-Final Cut} [4K].mkv", V4K),
    ("Gladiator (2000) {edition-Extended} [1080p]/"
     "Gladiator (2000) {edition-Extended} [1080p].mkv", V + 1),
    ("Gladiator (2000) {imdb-tt0172495}/Gladiator (2000).mkv", V),
    ("Heat (1995) [1080p]/Heat (1995) [1080p].mkv", V),
]


def folders_after(tc, files, settings):
    """The movie folders of the listing after the whole first plan."""
    rows, contents = listing(files)
    _layout, ops, _c = plan_rows(tc, rows, contents, settings)
    rows2, _contents2 = apply_in_memory(rows, contents, ops)
    return sorted({r[0].rsplit("/", 1)[0] for r in rows2 if "/" in r[0]})


def rescanned_identities(tc, files, settings):
    """Identities of the units in the listing after the whole first plan, by video path."""
    rows, contents = listing(files)
    _layout, ops, _c = plan_rows(tc, rows, contents, settings)
    rows2, contents2 = apply_in_memory(rows, contents, ops)
    result = scan.scan_library(ListingFS(rows2, root="/test/Movies", contents=contents2), settings)
    return {u.videos[0].relpath: identify.identify_unit(u) for u in result.units if u.videos}


class SharedEditionFolderKeepsIdTest(unittest.TestCase):
    """Bug 20: the shared edition folder keeps its id tag, so the tidy settles."""

    def test_messy_pair_settles_in_one_run(self):
        for target in ("jellyfin", "emby"):
            for files in (MESSY_PAIR, MESSY_PAIR_BRACKETS):
                with self.subTest(target=target, first=files[0][0]):
                    settings = Settings(target=target)
                    self.assertEqual(folders_after(self, files, settings),
                                     ["Blade Runner (1982) [imdbid-tt0083658]"])
                    self.assertEqual(second_plan_steps(self, files, settings), [])

    def test_gladiator_shared_folder_is_left_alone(self):
        for target in ("jellyfin", "emby", "kodi"):
            with self.subTest(target=target):
                _layout, ops, _c = plan_files(self, GLADIATOR, Settings(target=target))
                self.assertEqual(steps(ops), [])

    def test_folder_of_two_movies_does_not_lend_its_tag(self):
        files = [
            ("Gladiator (2000) [imdbid-tt0172495]/Gladiator (2000).mkv", V),
            ("Gladiator (2000) [imdbid-tt0172495]/Heat (1995).mkv", V + 1),
        ]
        folders = folders_after(self, files, Settings(target="jellyfin"))
        self.assertEqual(folders, ["Gladiator (2000)", "Heat (1995)"])


class TidiedBy202Test(unittest.TestCase):
    """Bug 21: a 2.0.2 layout is merged in one run, and the run after plans nothing."""

    def test_one_folder_targets_merge_once(self):
        cases = (("jellyfin", TIDY_202_JELLYFIN), ("emby", TIDY_202_JELLYFIN),
                 ("kodi", TIDY_202_KODI))
        for target, files in cases:
            with self.subTest(target=target):
                settings = Settings(target=target)
                _layout, ops, _c = plan_files(self, files, settings)
                self.assertTrue(steps(ops))             # the one-time merge
                self.assertEqual(second_plan_steps(self, files, settings), [])
                folders = folders_after(self, files, settings)
                self.assertIn("Blade Runner (1982)", folders)
                self.assertEqual(len([f for f in folders if f.startswith("Gladiator")]), 1)

    def test_plex_layout_is_left_alone(self):
        _layout, ops, _c = plan_files(self, TIDY_202_PLEX, Settings())
        self.assertEqual(steps(ops), [])

    def test_changelog_mentions_the_merge(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "CHANGELOG.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        section = text.split("## 2.1.0", 1)[1].split("\n## ", 1)[0]
        self.assertIn("one-time", section)
        self.assertIn("2.0.2", section)


class KodiKeepsIdTagTest(unittest.TestCase):
    """Bug 22: Kodi and generic keep an id tag that is already there, and never add one."""

    def test_existing_tag_survives_and_rescan_has_the_id(self):
        cases = (
            ("Gladiator.2000.1080p {imdb-tt0172495}/Gladiator.2000.1080p.mkv",
             "Gladiator (2000) {imdb-tt0172495} [1080p]", "imdb_id", "tt0172495"),
            ("Heat 1995 [tmdbid-949]/Heat 1995.mkv", "Heat (1995) [tmdbid-949]", "tmdb_id", 949),
        )
        for target in ("kodi", "generic"):
            for src, folder, field, value in cases:
                with self.subTest(target=target, src=src):
                    settings = Settings(target=target)
                    files = [(src, V)]
                    self.assertEqual(folders_after(self, files, settings), [folder])
                    idents = list(rescanned_identities(self, files, settings).values())
                    self.assertEqual(len(idents), 1)
                    self.assertEqual(str(getattr(idents[0], field)), str(value))
                    self.assertEqual(second_plan_steps(self, files, settings), [])

    def test_kodi_never_adds_an_id(self):
        for choice in ("none", "imdb", "tmdb"):
            with self.subTest(id_tag=choice):
                settings = Settings(target="kodi", id_tag=choice)
                files = [("Heat 1995/Heat 1995.mkv", V)]
                self.assertEqual(folders_after(self, files, settings), ["Heat (1995)"])

    def test_kodi_tidy_folder_with_tag_plans_nothing(self):
        files = [("Gladiator (2000) {imdb-tt0172495}/Gladiator (2000).mkv", V)]
        _layout, ops, _c = plan_files(self, files, Settings(target="kodi"))
        self.assertEqual(steps(ops), [])


class PlexUnchangedTest(unittest.TestCase):
    def test_plex_splits_a_shared_edition_folder_as_before(self):
        self.assertEqual(folders_after(self, GLADIATOR, Settings()),
                         ["Gladiator (2000)", "Gladiator (2000) {edition-Extended}"])

    def test_plex_messy_pair(self):
        self.assertEqual(folders_after(self, MESSY_PAIR, Settings()),
                         ["Blade Runner (1982) {edition-Final Cut} {imdb-tt0083658} [1080p]",
                          "Blade Runner (1982) {imdb-tt0083658}"])


if __name__ == "__main__":
    unittest.main()
