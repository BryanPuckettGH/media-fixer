"""Tests for the "target" option: which media server the tidy names are made for.

Run: python3 -B -m unittest tests.test_target -v
Everything is built in memory with the factories of test_organize.
"""
import unittest

from plexfixer.models import Settings, to_jsonable, normalize_target
from plexfixer.organize import movie_folder_name
from plexfixer.tv import plan as tvp
from tests import test_organize as to


def plan_one(target, folder="Gladiator.2000.Extended.1080p", id_tag="imdb", edition="Extended",
             ident_edition=True, files=None):
    unit = to.make_unit(folder, files or ["Gladiator.2000.Extended.1080p.mkv"], tier=1080)
    ident = to.ident(unit, "Gladiator", 2000, key="imdb:tt0172495",
                     edition=edition if ident_edition else None)
    import dataclasses
    ident = dataclasses.replace(ident, imdb_id="tt0172495", tmdb_id=98)
    layout, ops, _c = to.run_plan(None_tc(), to.make_scan([unit]), {unit.id: ident},
                                  settings=Settings(id_tag=id_tag, target=target))
    return to.item_for(layout, unit.id), ops, unit


class _TC(unittest.TestCase):
    def runTest(self):
        pass


def None_tc():
    return _TC()


class FolderNameTest(unittest.TestCase):
    def test_plex_is_the_default_and_unchanged(self):
        args = ("Gladiator", 2000, "Extended", None, "1080p", "imdb-tt0172495")
        plain = movie_folder_name(*args)
        self.assertEqual(plain, "Gladiator (2000) {edition-Extended} {imdb-tt0172495} [1080p]")
        self.assertEqual(movie_folder_name(*args, target="plex"), plain)
        self.assertEqual(movie_folder_name(*args, target="infuse"), plain)

    def test_jellyfin_and_emby(self):
        for target in ("jellyfin", "emby"):
            self.assertEqual(
                movie_folder_name("Gladiator", 2000, "Extended", None, "1080p", "imdb-tt0172495",
                                  target=target),
                "Gladiator (2000) [imdbid-tt0172495] [1080p]")
            self.assertEqual(
                movie_folder_name("Gladiator", 2000, None, None, None, "tmdb-98", target=target),
                "Gladiator (2000) [tmdbid-98]")

    def test_kodi_and_generic_write_no_id(self):
        for target in ("kodi", "generic"):
            self.assertEqual(
                movie_folder_name("Gladiator", 2000, "Extended", None, "1080p", "imdb-tt0172495",
                                  target=target),
                "Gladiator (2000) [1080p]")

    def test_unknown_target_means_plex(self):
        self.assertEqual(normalize_target("nonsense"), "plex")
        self.assertEqual(normalize_target(None), "plex")
        self.assertEqual(normalize_target(" Jellyfin "), "jellyfin")


class PlanTest(unittest.TestCase):
    def test_plex_plan_has_no_target_key(self):
        self.assertNotIn("target", to_jsonable(Settings()))
        self.assertEqual(to_jsonable(Settings(target="kodi"))["target"], "kodi")

    def test_plex_names(self):
        item, _ops, _u = plan_one("plex")
        self.assertEqual(item.target_folder,
                         "Gladiator (2000) {edition-Extended} {imdb-tt0172495} [1080p]")

    def test_jellyfin_edition_ends_the_file_name(self):
        item, ops, _u = plan_one("jellyfin")
        self.assertEqual(item.target_folder, "Gladiator (2000) [imdbid-tt0172495] [1080p]")
        dsts = [o.dst for o in ops if o.op == "move" and o.dst.endswith(".mkv")]
        self.assertEqual(dsts, ["Gladiator (2000) [imdbid-tt0172495] [1080p]/"
                                "Gladiator (2000) [1080p] - Extended.mkv"])

    def test_kodi_names(self):
        item, ops, _u = plan_one("kodi")
        self.assertEqual(item.target_folder, "Gladiator (2000) [1080p]")
        dsts = [o.dst for o in ops if o.op == "move" and o.dst.endswith(".mkv")]
        self.assertEqual(dsts, ["Gladiator (2000) [1080p]/Gladiator (2000) [1080p] - Extended.mkv"])

    def test_existing_tag_in_either_syntax_is_kept(self):
        for folder in ("Alien (1979) {imdb-tt0078748}", "Alien (1979) [imdbid-tt0078748]"):
            unit = to.make_unit(folder, ["Alien (1979).mkv"], tier=1080)
            ident = to.ident(unit, "Alien", 1979, key="name:alien|1979")
            layout, _ops, _c = to.run_plan(_TC(), to.make_scan([unit]), {unit.id: ident},
                                           settings=Settings(quality_tags=False, target="plex"))
            self.assertEqual(to.item_for(layout, unit.id).target_folder,
                             "Alien (1979) {imdb-tt0078748}", folder)
            layout, _ops, _c = to.run_plan(_TC(), to.make_scan([unit]), {unit.id: ident},
                                           settings=Settings(quality_tags=False, target="jellyfin"))
            self.assertEqual(to.item_for(layout, unit.id).target_folder,
                             "Alien (1979) [imdbid-tt0078748]", folder)

    def test_two_editions_share_one_folder_for_jellyfin(self):
        a = to.make_unit("Gladiator (2000)", ["Gladiator (2000).mkv"], tier=1080)
        b = to.make_unit("Gladiator Extended (2000)", ["Gladiator Extended (2000).mkv"], tier=1080)
        ids = {a.id: to.ident(a, "Gladiator", 2000, key="imdb:tt0172495"),
               b.id: to.ident(b, "Gladiator", 2000, key="imdb:tt0172495", edition="Extended")}
        layout, ops, _c = to.run_plan(_TC(), to.make_scan([a, b]), ids,
                                      settings=Settings(quality_tags=False, target="jellyfin"))
        self.assertEqual({to.item_for(layout, u.id).target_folder for u in (a, b)},
                         {"Gladiator (2000)"})
        dsts = sorted(o.dst for o in ops if o.op == "move" and o.dst.endswith(".mkv"))
        # the plain copy already is where it belongs; the extended one joins it
        self.assertEqual(dsts, ["Gladiator (2000)/Gladiator (2000) - Extended.mkv"])


class TvTest(unittest.TestCase):
    def info(self, tag=None):
        return tvp.ShowInfo(key="k", title="Show", year=2010, tvdb_id=81189, folder_tag=tag)

    def test_tvdb_tag_per_target(self):
        want = {"plex": "Show (2010) {tvdb-81189}", "infuse": "Show (2010) {tvdb-81189}",
                "jellyfin": "Show (2010) [tvdbid-81189]", "emby": "Show (2010) [tvdbid-81189]",
                "kodi": "Show (2010)", "generic": "Show (2010)"}
        for target, name in want.items():
            opts = tvp.TvOptions(id_tag="tvdb", target=target)
            self.assertEqual(tvp.show_folder_name(self.info(), opts), name, target)

    def test_existing_folder_tag_is_converted(self):
        opts = tvp.TvOptions(target="jellyfin")
        self.assertEqual(tvp.show_folder_name(self.info("{tvdb-5}"), opts), "Show (2010) [tvdbid-5]")
        self.assertEqual(tvp.show_folder_name(self.info("{tvdb-5}"), tvp.TvOptions()),
                         "Show (2010) {tvdb-5}")


if __name__ == "__main__":
    unittest.main()
