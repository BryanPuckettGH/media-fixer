"""Tests for the Mac app choices in decide/organize/report (keep policy, naming, TV guard).

Run: python3 -B -m unittest tests.test_policy -v
Everything is built in memory with the factories of test_decide / test_organize;
nothing on disk is read or written.
"""
import dataclasses
import unittest

from plexfixer import report
from plexfixer.decide import decide, keep_policy, looks_like_tv, tv_name_hint
from plexfixer.models import (
    DuplicateGroup,
    Member,
    Plan,
    ProbeInfo,
    QualityFlag,
    Settings,
    to_jsonable,
)
from plexfixer.organize import NOTE_TV, movie_folder_name, plan_layout
from tests import test_decide as td
from tests import test_organize as to

GB = td.GB
MB = td.MB


def top_gun(quality, size=2 * GB, mbps=8.0, minutes=100.0, extra=""):
    """One copy of Top Gun (1986) with the same .nfo ids as the others."""
    nfo = td.make_nfo(imdb="tt0092099", title="Top Gun", year=1986)
    folder = "Top Gun (1986) {}{}".format(quality, extra)
    return td.make_unit(folder, nfo=nfo, size=size, mbps=mbps, minutes=minutes)


def only_group(groups):
    found = td.dup_groups(groups)
    assert len(found) == 1, found
    return found[0]


# ---------------------------------------------------------------------------
# decide.py: keep policy
# ---------------------------------------------------------------------------

class KeepPolicyTest(unittest.TestCase):
    def test_policy_values(self):
        self.assertEqual(keep_policy(Settings()), "highest")
        self.assertEqual(keep_policy(Settings(keep_policy="Lowest ")), "lowest")
        self.assertEqual(keep_policy(Settings(keep_policy="smallest")), "smallest")
        self.assertEqual(keep_policy(Settings(keep_policy="nonsense")), "highest")
        self.assertEqual(keep_policy(None), "highest")

    def test_highest_is_todays_choice_exactly(self):
        units = [top_gun("2160p"), top_gun("1080p"), top_gun("720p", size=1 * GB),
                 top_gun("1080p", extra=" BluRay", mbps=8.2, size=3 * GB)]
        for settings in ({}, {"keep_1080p_with_4k": True}, {"four_k_only": True}):
            ids = td.identify_units(units)
            plain = decide(units, ids, Settings(**settings))
            ids2 = td.identify_units(units)
            named = decide(units, ids2, Settings(keep_policy="highest", **settings))
            bogus = decide(units, td.identify_units(units),
                           Settings(keep_policy="unknown", **settings))
            self.assertEqual(to_jsonable(plain), to_jsonable(named))
            self.assertEqual(to_jsonable(plain), to_jsonable(bogus))

    def test_lowest_keeps_the_lowest_good_copy(self):
        hd, sd, low = top_gun("1080p"), top_gun("720p"), top_gun("240p", size=700 * MB)
        _, groups, _ = td.run([hd, sd, low], Settings(keep_policy="lowest"))
        group = only_group(groups)
        self.assertEqual(td.actions(group), {sd.id: "keep", hd.id: "remove", low.id: "remove"})
        why = td.reasons(group)
        self.assertEqual(why[hd.id], "1080p copy; you chose to keep the lowest quality that is "
                                     "still at least 480p, so the 720p copy is kept")
        self.assertIn("below the 480p minimum", why[low.id])
        self.assertIn("lowest quality that is still at least 480p", why[sd.id])
        self.assertTrue(why[sd.id].startswith("kept: 720p"))
        self.assertEqual(group.status, "auto")
        self.assertEqual(group.reclaim_bytes, hd.all_bytes + low.all_bytes)

    def test_lowest_respects_min_tier(self):
        hd, sd, dvd = top_gun("1080p"), top_gun("720p"), top_gun("480p")
        _, groups, _ = td.run([hd, sd, dvd], Settings(keep_policy="lowest", min_tier=720))
        self.assertEqual(only_group(groups).keeper_id, sd.id)
        _, groups, _ = td.run([hd, sd, dvd], Settings(keep_policy="lowest"))
        self.assertEqual(only_group(groups).keeper_id, dvd.id)

    def test_lowest_same_tier_is_decided_like_today(self):
        a = top_gun("720p", mbps=9.0, size=3 * GB)
        b = top_gun("720p", extra=" WEB", mbps=4.0, size=2 * GB)
        hd = top_gun("1080p")
        _, groups, _ = td.run([a, b, hd], Settings(keep_policy="lowest"))
        group = only_group(groups)
        self.assertEqual(group.keeper_id, a.id)          # higher bitrate wins inside the tier
        self.assertIn("lower bitrate", td.reasons(group)[b.id])

    def test_lowest_falls_back_to_the_best_copy(self):
        a, b = top_gun("240p", size=700 * MB), top_gun("240p", extra=" VHS", size=600 * MB,
                                                       mbps=2.0)
        a.probe = td.make_probe(640, 360, mbps=3.0)       # 360p: still below 480p
        _, groups, _ = td.run([a, b], Settings(keep_policy="lowest"))
        group = only_group(groups)
        self.assertEqual(group.keeper_id, a.id)
        self.assertIn("best copy", td.reasons(group)[a.id])
        self.assertIn("so the best copy is kept", td.reasons(group)[a.id])

    def test_smallest_keeps_the_smallest_good_copy(self):
        small_hd = top_gun("1080p", size=2 * GB)
        big_sd = top_gun("720p", size=3 * GB)
        big_hd = top_gun("1080p", extra=" Remux", size=8 * GB, mbps=30.0)
        _, groups, _ = td.run([small_hd, big_sd, big_hd], Settings(keep_policy="smallest"))
        group = only_group(groups)
        self.assertEqual(group.keeper_id, small_hd.id)
        why = td.reasons(group)
        self.assertIn("bigger file (8.0 GB vs 2.0 GB); you chose to keep the smallest copy",
                      why[big_hd.id])
        self.assertIn("bigger file", why[big_sd.id])
        self.assertTrue(why[small_hd.id].startswith("kept: smallest copy (2.0 GB, 1080p)"))
        self.assertEqual(group.status, "auto")

    def test_bad_copies_never_win(self):
        good = top_gun("720p", size=3 * GB)
        broken = top_gun("1080p", extra=" broken", size=1 * GB)
        broken.probe = td.make_probe(ok=False)
        tiny = top_gun("1080p", extra=" tiny", size=30 * MB)
        clip = top_gun("1080p", extra=" clip", size=300 * MB, minutes=3.0)
        low = top_gun("240p", size=500 * MB)
        unknown = top_gun("1080p", extra=" unknown size", size=-1)
        units = [good, broken, tiny, clip, low, unknown]
        for policy in ("lowest", "smallest"):
            _, groups, _ = td.run(units, Settings(keep_policy=policy))
            group = only_group(groups)
            self.assertEqual(group.keeper_id, good.id, policy)
            why = td.reasons(group)
            self.assertIn("probably a sample", why[tiny.id], policy)
            self.assertIn("probably a sample", why[clip.id], policy)
            self.assertIn("unreadable", why[broken.id], policy)
            self.assertIn("file size is unknown", why[unknown.id], policy)
            self.assertIn("below the 480p minimum", why[low.id], policy)

    def test_unknown_quality_never_wins(self):
        good = top_gun("720p", size=3 * GB)
        nameless = td.make_unit("Top Gun (1986)", size=1 * GB, probe=None,
                                nfo=td.make_nfo(imdb="tt0092099", title="Top Gun", year=1986))
        _, groups, _ = td.run([good, nameless], Settings(keep_policy="smallest"))
        group = only_group(groups)
        self.assertEqual(group.keeper_id, good.id)
        self.assertIn("unknown quality", td.reasons(group)[nameless.id])

    def test_smallest_copy_that_is_shorter_needs_a_look(self):
        full = top_gun("1080p", size=4 * GB, minutes=110.0)
        cut = top_gun("1080p", extra=" cut", size=2 * GB, minutes=100.0)
        _, groups, _ = td.run([full, cut], Settings(keep_policy="smallest"))
        group = only_group(groups)
        self.assertEqual(group.keeper_id, cut.id)
        self.assertEqual(group.status, "review")
        self.assertTrue({"duration_differs", "duration_mismatch"} & set(group.flags))

    def test_smallest_exact_size_tie_needs_a_look(self):
        a = top_gun("1080p", size=2 * GB)
        b = top_gun("1080p", extra=" WEB", size=2 * GB, mbps=4.0)
        _, groups, _ = td.run([a, b], Settings(keep_policy="smallest"))
        group = only_group(groups)
        self.assertEqual(group.status, "review")
        self.assertIn("same file size", td.reasons(group)[group.members[1].unit_id])


class FourKPolicyTest(unittest.TestCase):
    def test_lowest_undecided_keeps_1080p_and_needs_a_look(self):
        uhd, hd = top_gun("2160p", size=20 * GB), top_gun("1080p")
        _, groups, _ = td.run([uhd, hd], Settings(keep_policy="lowest"))
        group = only_group(groups)
        self.assertEqual(td.actions(group), {hd.id: "keep", uhd.id: "remove"})
        self.assertIn("4k_and_1080p", group.flags)
        self.assertEqual(group.status, "review")
        self.assertIn("so the 1080p copy is kept", td.reasons(group)[uhd.id])

    def test_keep_both_still_keeps_both(self):
        uhd, hd, sd = top_gun("2160p", size=20 * GB), top_gun("1080p"), top_gun("720p")
        for policy in ("lowest", "smallest"):
            _, groups, _ = td.run([uhd, hd, sd], Settings(keep_policy=policy,
                                                          keep_1080p_with_4k=True))
            group = only_group(groups)
            self.assertEqual(td.actions(group), {uhd.id: "keep", hd.id: "keep", sd.id: "remove"},
                             policy)
            self.assertEqual(td.reasons(group)[hd.id], td.KEEP_1080P_REASON)

    def test_keep_both_never_keeps_a_sample_as_the_1080p_version(self):
        uhd, hd = top_gun("2160p", size=20 * GB), top_gun("1080p", size=4 * GB, mbps=6.0)
        clip = top_gun("1080p", extra=" sample", size=120 * MB, minutes=2.0, mbps=12.0)
        _, groups, _ = td.run([uhd, hd, clip], Settings(keep_policy="lowest",
                                                        keep_1080p_with_4k=True))
        group = only_group(groups)
        self.assertEqual(td.actions(group), {uhd.id: "keep", hd.id: "keep", clip.id: "remove"})

    def test_4k_only_keeps_the_4k_copy_without_a_look(self):
        uhd, hd = top_gun("2160p", size=20 * GB), top_gun("1080p")
        for policy in ("lowest", "smallest"):
            _, groups, _ = td.run([uhd, hd], Settings(keep_policy=policy, four_k_only=True))
            group = only_group(groups)
            self.assertEqual(td.actions(group), {uhd.id: "keep", hd.id: "remove"}, policy)
            self.assertEqual(group.status, "auto", policy)
            self.assertIn("your 4K choice comes first", td.reasons(group)[uhd.id])

    def test_smallest_4k_file_follows_the_usual_4k_rule(self):
        uhd, hd = top_gun("2160p", size=5 * GB), top_gun("1080p", size=9 * GB)
        _, groups, _ = td.run([uhd, hd], Settings(keep_policy="smallest"))
        group = only_group(groups)
        self.assertEqual(td.actions(group), {uhd.id: "keep", hd.id: "remove"})
        self.assertIn("4k_and_1080p", group.flags)
        self.assertEqual(group.status, "review")

    def test_4k_next_to_only_lower_copies_follows_the_policy(self):
        uhd, sd = top_gun("2160p", size=20 * GB), top_gun("720p")
        _, groups, _ = td.run([uhd, sd], Settings(keep_policy="lowest", four_k_only=True))
        group = only_group(groups)
        self.assertEqual(td.actions(group), {sd.id: "keep", uhd.id: "remove"})
        self.assertNotIn("4k_and_1080p", group.flags)


# ---------------------------------------------------------------------------
# TV-episode guard
# ---------------------------------------------------------------------------

TV_NAMES = [
    "Bluey.2018.S02.1080p.WEBRip.x264.AAC5.1-[YTS.MX]",
    "Bluey (2018) [S02] [1080p] [WEBRip] [5.1] [YTS.MX]",
    "The.Office.US.S01E02.Diversity.Day.720p",
    "Breaking Bad s1e2",
    "Show - S01 E02 - Pilot",
    "Show - 1x02 - The Title",
    "Show (2005) 1x02",
    "Show (2010) Season 2",
    "Show [Season 2]",
    "Show Season 1 Episode 3",
    "Season 2",
    "Season 02",
    "Show (2019) Complete Season 1",
    "Show (2015) Seasons 1-3",
]
MOVIE_NAMES = [
    "2001 - A Space Odyssey (1968)",
    "2001.A.Space.Odyssey.1968.1080p.BluRay.x264",
    "Se7en (1995)",
    "Se7en.1995.REMASTERED.1080p.BluRay",
    "Seven Pounds (2008)",
    "Ocean's Eleven (2001)",
    "Ocean's 8 (2018) 1080p",
    "Open Season 2 (2008) 720p",
    "Open.Season.3.2010.720p.BluRay.x264",
    "S21 - The Khmer Rouge Killing Machine (2003)",
    "10x10 (2018)",
    "5x2 (2004)",
    "S1m0ne (2002)",
    "Star Wars - Episode IV - A New Hope (1977)",
    "Star.Wars.Episode.4.A.New.Hope.1977.1080p",
    "The Four Seasons (1981)",
    "A Man for All Seasons (1966)",
    "Season of the Witch (2011)",
    "Fantastic Four (2015) 1920x1080",
    "Spy Kids 3-D - Game Over (2003)",
    "Top Gun - Maverick (2022) [4K HDR]",
    "Harry Potter and the Deathly Hallows Part 1 (2010) 2160p",
]


class TvGuardTest(unittest.TestCase):
    def test_tv_names(self):
        for name in TV_NAMES:
            self.assertTrue(tv_name_hint(name), name)

    def test_movie_names_are_not_tv(self):
        for name in MOVIE_NAMES:
            self.assertFalse(tv_name_hint(name), name)

    def test_unit_check_uses_video_and_own_folder(self):
        bluey = to.make_unit("Bluey (2018) [S02] [1080p] [WEBRip] [5.1] [YTS.MX]",
                             ["Bluey.2018.S02.1080p.WEBRip.x264.AAC5.1-[YTS.MX].mp4"])
        season = to.make_unit("Bluey/Season 2", ["Episode 1.mkv"])
        movie = to.make_unit("Open Season 2 (2008) 720p", ["Open Season 2 (2008) 720p.mp4"])
        self.assertTrue(looks_like_tv(bluey))
        self.assertTrue(looks_like_tv(season))
        self.assertFalse(looks_like_tv(movie))

    def test_bluey_is_left_alone(self):
        bluey = to.make_unit("Bluey (2018) [S02] [1080p] [WEBRip] [5.1] [YTS.MX]",
                             ["Bluey.2018.S02.1080p.WEBRip.x264.AAC5.1-[YTS.MX].mp4",
                              "www.YTS.MX.jpg"], tier=1080)
        ids = {bluey.id: to.ident(bluey, "Bluey", 2018, confidence="medium")}
        layout, ops, _c = to.run_plan(self, to.make_scan([bluey]), ids)
        self.assertEqual(ops, [])
        item = to.item_for(layout, bluey.id)
        self.assertFalse(item.changed)
        self.assertEqual(item.target_folder, bluey.folder_relpath)
        self.assertEqual(item.notes[0], NOTE_TV)

    def test_two_episodes_are_never_removed_as_duplicates(self):
        e1 = to.make_unit("Bluey (2018)", ["Bluey.2018.S02E01.1080p.mkv", "Bluey.2018.S02E02.1080p.mkv"],
                          shared=True, tier=1080)
        e2 = dataclasses.replace(e1, id=e1.videos[1].relpath, videos=[e1.videos[1]])
        e1.videos = [e1.videos[0]]
        ids = {e1.id: to.ident(e1, "Bluey", 2018, key="name:bluey|2018"),
               e2.id: to.ident(e2, "Bluey", 2018, key="name:bluey|2018")}
        groups, flags = decide([e1, e2], ids, Settings())
        self.assertEqual(groups, [])
        # Even a plan that says to remove one episode does not touch it.
        group = DuplicateGroup("name:bluey|2018|", "Bluey", 2018, None, "name:bluey|2018",
                               [Member(e1.id, "keep", "best"), Member(e2.id, "remove", "dup")],
                               e1.id, "auto")
        layout, ops, _c = to.run_plan(self, to.make_scan([e1, e2]), ids, [group])
        self.assertEqual(ops, [])
        self.assertEqual({i.unit_id for i in layout}, {e1.id, e2.id})

    def test_tv_library_type_turns_the_guard_off(self):
        bluey = to.make_unit("Bluey (2018) [S02]", ["Bluey.2018.S02.1080p.mp4"], tier=1080)
        ids = {bluey.id: to.ident(bluey, "Bluey", 2018)}
        _l, ops, _c = to.run_plan(self, to.make_scan([bluey]), ids,
                                  settings=Settings(library_type="tv"))
        self.assertTrue(any(o.op == "move" for o in ops))

    def test_low_quality_episode_is_not_held(self):
        good = to.make_unit("Bluey (2018) 1080p", ["Bluey (2018) 1080p.mkv"], tier=1080)
        ep = to.make_unit("Bluey (2018) [S02] 240p", ["Bluey.2018.S02.240p.mkv"], tier=240)
        key = "imdb:tt7678620"
        ids = {good.id: to.ident(good, "Bluey", 2018, key=key),
               ep.id: to.ident(ep, "Bluey", 2018, key=key)}
        flag = QualityFlag(ep.id, "very_low_resolution", "426x240 (240p)", "remove")
        _l, ops, _c = to.run_plan(self, to.make_scan([good, ep]), ids, flags=[flag])
        self.assertFalse([o for o in ops if o.unit_id == ep.id])


# ---------------------------------------------------------------------------
# organize.py: naming choices
# ---------------------------------------------------------------------------

def alien(folder="Alien.1979.1080p.BluRay", tier=1080, files=None):
    stem = folder
    files = files or [stem + ".mkv", stem + ".nfo", "poster.jpg", stem + ".en.srt"]
    return to.make_unit(folder, files, tier=tier)


def alien_ids(unit, **extra):
    base = to.ident(unit, "Alien", 1979, key="imdb:tt0078748")
    return {unit.id: dataclasses.replace(base, imdb_id="tt0078748", tmdb_id=348, **extra)}


class NamingChoicesTest(unittest.TestCase):
    def test_movie_folder_name_with_an_id(self):
        self.assertEqual(movie_folder_name("Alien", 1979, None), "Alien (1979)")
        self.assertEqual(movie_folder_name("Alien", 1979, None, id_tag="imdb-tt0078748"),
                         "Alien (1979) {imdb-tt0078748}")
        self.assertEqual(movie_folder_name("Gladiator", 2000, "Extended Edition", quality="1080p",
                                           id_tag="tmdb-98"),
                         "Gladiator (2000) {edition-Extended} {tmdb-98} [1080p]")
        long_name = movie_folder_name("A" * 200, 1999, "Extended", 2, "4K HDR", "imdb-tt0000001")
        self.assertTrue(long_name.endswith(
            " (1999) (2) {edition-Extended} {imdb-tt0000001} [4K HDR]"), long_name)
        self.assertLessEqual(len(long_name), 110)

    def test_defaults_keep_todays_names(self):
        unit = alien()
        ids = alien_ids(unit)
        a = plan_layout(to.make_scan([unit]), ids, [], [], Settings())
        b = plan_layout(to.make_scan([unit]), ids, [], [],
                        Settings(quality_tags=True, id_tag="none", use_collections=True))
        self.assertEqual(to_jsonable(a), to_jsonable(b))
        self.assertEqual(a[0][0].target_folder, "Alien (1979) [1080p]")

    def test_no_quality_tags(self):
        unit = alien()
        layout, ops, _c = to.run_plan(self, to.make_scan([unit]), alien_ids(unit),
                                      settings=Settings(quality_tags=False))
        item = to.item_for(layout, unit.id)
        self.assertEqual(item.target_folder, "Alien (1979)")
        self.assertEqual(item.target_video_names, ["Alien (1979).mkv"])
        moves = to.move_map(ops)
        self.assertEqual(moves[unit.subtitles[0].relpath], "Alien (1979)/Alien (1979).en.srt")
        self.assertFalse(any("[" in (o.dst or "") for o in ops))

    def test_no_quality_tags_versions_keep_distinct_names(self):
        k4 = to.make_unit("Dune (2021) 2160p", ["Dune (2021) 2160p.mkv"], tier=2160)
        hd = to.make_unit("Dune.2021.1080p.WEB", ["Dune.2021.1080p.WEB.mkv"], tier=1080)
        key = "imdb:tt1160419"
        ids = {k4.id: to.ident(k4, "Dune", 2021, key=key), hd.id: to.ident(hd, "Dune", 2021, key=key)}
        group = DuplicateGroup(key + "|", "Dune", 2021, None, key,
                               [Member(k4.id, "keep", "best"), Member(hd.id, "keep", "1080p too")],
                               k4.id, "auto", flags=["4k_and_1080p"])
        layout, _ops, _c = to.run_plan(self, to.make_scan([k4, hd]), ids, [group],
                                       settings=Settings(quality_tags=False))
        self.assertEqual({i.target_folder for i in layout}, {"Dune (2021)"})
        self.assertEqual(to.item_for(layout, k4.id).target_video_names, ["Dune (2021) - 4K.mkv"])
        self.assertEqual(to.item_for(layout, hd.id).target_video_names, ["Dune (2021) - 1080p.mkv"])

    def test_imdb_id_in_the_folder_only(self):
        unit = alien()
        layout, ops, _c = to.run_plan(self, to.make_scan([unit]), alien_ids(unit),
                                      settings=Settings(id_tag="imdb"))
        item = to.item_for(layout, unit.id)
        self.assertEqual(item.target_folder, "Alien (1979) {imdb-tt0078748} [1080p]")
        self.assertEqual(item.target_video_names, ["Alien (1979) [1080p].mkv"])
        moves = to.move_map(ops)
        self.assertEqual(moves[unit.nfos[0].relpath],
                         "Alien (1979) {imdb-tt0078748} [1080p]/Alien (1979) [1080p].nfo")
        self.assertEqual(moves[unit.subtitles[0].relpath],
                         "Alien (1979) {imdb-tt0078748} [1080p]/Alien (1979) [1080p].en.srt")

    def test_tmdb_id_with_an_edition(self):
        unit = to.make_unit("Gladiator.2000.EXTENDED.1080p", ["Gladiator.2000.EXTENDED.1080p.mkv"],
                            tier=1080)
        base = to.ident(unit, "Gladiator", 2000, key="imdb:tt0172495", edition="Extended Edition")
        ids = {unit.id: dataclasses.replace(base, imdb_id="tt0172495", tmdb_id=98)}
        layout, _o, _c = to.run_plan(self, to.make_scan([unit]), ids,
                                     settings=Settings(id_tag="tmdb"))
        item = to.item_for(layout, unit.id)
        self.assertEqual(item.target_folder, "Gladiator (2000) {edition-Extended} {tmdb-98} [1080p]")
        self.assertEqual(item.target_video_names, ["Gladiator (2000) {edition-Extended} [1080p].mkv"])

    def test_no_id_known_adds_nothing(self):
        unit = alien()
        ids = {unit.id: dataclasses.replace(to.ident(unit, "Alien", 1979), imdb_id=None,
                                            tmdb_id=348)}
        layout, _o, _c = to.run_plan(self, to.make_scan([unit]), ids,
                                     settings=Settings(id_tag="imdb"))
        self.assertEqual(to.item_for(layout, unit.id).target_folder, "Alien (1979) [1080p]")
        bad = {unit.id: dataclasses.replace(to.ident(unit, "Alien", 1979), imdb_id="nm0000123")}
        layout, _o, _c = to.run_plan(self, to.make_scan([unit]), bad,
                                     settings=Settings(id_tag="imdb"))
        self.assertEqual(to.item_for(layout, unit.id).target_folder, "Alien (1979) [1080p]")

    def test_renamed_movie_needs_no_second_rename(self):
        """plan -> the files at their new names -> plan again: nothing moves."""
        cases = [
            (Settings(id_tag="imdb"), {}),
            (Settings(id_tag="tmdb", quality_tags=False), {}),
            (Settings(id_tag="imdb"), {"edition": "Director's Cut"}),
            (Settings(quality_tags=False), {}),
        ]
        for settings, extra in cases:
            unit = alien()
            ids = alien_ids(unit, **extra)
            layout, ops, _c = to.run_plan(self, to.make_scan([unit]), ids, settings=settings)
            item = to.item_for(layout, unit.id)
            moved = to.move_map(ops)
            new_files = [moved.get(e.relpath, e.relpath).split("/", 1)[1]
                         for e in unit.videos + unit.nfos + unit.artwork + unit.subtitles]
            again = to.make_unit(item.target_folder, new_files, tier=1080)
            ids2 = {again.id: dataclasses.replace(ids[unit.id])}
            _l2, ops2, _c2 = to.run_plan(self, to.make_scan([again]), ids2, settings=settings)
            self.assertEqual([o for o in ops2 if o.op in ("move", "mkdir", "to_holding")], [],
                             (settings, extra, item.target_folder))

    def test_id_already_in_the_folder_stays_when_the_scan_has_none(self):
        """A later scan without the online lookup must not rename the folder back."""
        folder = "Alien (1979) {imdb-tt0078748} [1080p]"
        again = to.make_unit(folder, ["Alien (1979) [1080p].mkv", "Alien (1979) [1080p].nfo"],
                             tier=1080)
        no_ids = {again.id: dataclasses.replace(to.ident(again, "Alien", 1979, key="name:alien|1979"),
                                                imdb_id=None, tmdb_id=None)}
        _l, ops, _c = to.run_plan(self, to.make_scan([again]), no_ids,
                                  settings=Settings(id_tag="imdb"))
        self.assertEqual([o for o in ops if o.op in ("move", "mkdir")], [])
        # A tmdb choice (or no id at all) never strips the imdb tag already in the name
        # (Plex naming audit, H1): the folder keeps it and nothing moves.
        for choice in ("tmdb", "none"):
            layout, ops, _c = to.run_plan(self, to.make_scan([again]), no_ids,
                                          settings=Settings(id_tag=choice))
            self.assertEqual(to.item_for(layout, again.id).target_folder, folder, choice)
            self.assertEqual([o for o in ops if o.op in ("move", "mkdir")], [], choice)

    def test_no_collection_folders(self):
        units = [to.make_unit("Top Gun (1986)", ["Top Gun (1986).mkv"]),
                 to.make_unit("Top Gun Maverick (2022)", ["Top Gun Maverick (2022).mkv"])]
        ids = {units[0].id: to.ident(units[0], "Top Gun", 1986, collection="Top Gun"),
               units[1].id: to.ident(units[1], "Top Gun: Maverick", 2022, collection="Top Gun")}
        _l, ops, colls = to.run_plan(self, to.make_scan(units), ids)
        self.assertEqual(list(colls), ["Top Gun"])
        layout, ops, colls = to.run_plan(self, to.make_scan(units), ids,
                                         settings=Settings(use_collections=False))
        self.assertEqual(colls, {})
        self.assertEqual({i.target_folder for i in layout},
                         {"Top Gun (1986)", "Top Gun - Maverick (2022)"})
        self.assertIsNone(to.item_for(layout, units[0].id).collection)
        self.assertFalse(any(o.op == "mkdir" and o.dst == "Top Gun" for o in ops))

    def test_no_collections_moves_movies_out_of_a_series_folder(self):
        units = [to.make_unit("Harry Potter/HP1 (2001)", ["HP1 (2001).mkv"], container="Harry Potter"),
                 to.make_unit("Harry Potter/HP2 (2002)", ["HP2 (2002).mkv"], container="Harry Potter")]
        ids = {units[0].id: to.ident(units[0], "HP1", 2001, collection="Harry Potter"),
               units[1].id: to.ident(units[1], "HP2", 2002, collection="Harry Potter")}
        layout, ops, colls = to.run_plan(self, to.make_scan(units), ids,
                                         settings=Settings(use_collections=False))
        self.assertEqual(colls, {})
        self.assertEqual({i.target_folder for i in layout}, {"HP1 (2001)", "HP2 (2002)"})
        self.assertIn("Harry Potter", {o.src for o in ops if o.op == "rmdir_if_empty"})

    def test_collection_min_movies_still_works(self):
        units = [to.make_unit("Top Gun (1986)", ["Top Gun (1986).mkv"]),
                 to.make_unit("Top Gun Maverick (2022)", ["Top Gun Maverick (2022).mkv"])]
        ids = {units[0].id: to.ident(units[0], "Top Gun", 1986, collection="Top Gun"),
               units[1].id: to.ident(units[1], "Top Gun: Maverick", 2022, collection="Top Gun")}
        _l, _o, colls = to.run_plan(self, to.make_scan(units), ids,
                                    settings=Settings(use_collections=True, collection_min_movies=3))
        self.assertEqual(colls, {})


# ---------------------------------------------------------------------------
# report.py: the choices in the header
# ---------------------------------------------------------------------------

class ReportChoicesTest(unittest.TestCase):
    def test_default_choices_text(self):
        text = report.choices_text(Settings())
        self.assertEqual(text, "Your choices: Duplicates: keep the best picture · picture quality "
                               "shown in names, like [1080p] · no IMDb or TMDB number in names · "
                               "series in collection folders (at least 2 movies).")

    def test_other_choices_text(self):
        text = report.choices_text(Settings(keep_policy="lowest", min_tier=720, quality_tags=False,
                                            id_tag="imdb", use_collections=False))
        self.assertIn("keep the lowest quality that is still at least 720p", text)
        self.assertIn("no picture quality in names", text)
        self.assertIn("IMDb number in folder names", text)
        self.assertIn("no collection folders", text)
        text = report.choices_text(Settings(keep_policy="smallest", id_tag="tmdb"))
        self.assertIn("keep the smallest file that is still at least 480p", text)
        self.assertIn("TMDB number in folder names", text)

    def _html(self, settings):
        uhd, hd = top_gun("2160p", size=20 * GB), top_gun("1080p")
        units = [uhd, hd]
        identities = td.identify_units(units)
        groups, flags = decide(units, identities, settings)
        scan = to.make_scan(units)
        layout, ops, colls = plan_layout(scan, identities, groups, flags, settings)
        plan = Plan(root="/test/Movies", created_at="2026-11-26T20:00:00-05:00", settings=settings,
                    holding_dir="/test/_Plex Fixer Holding", scan=scan, identities=identities,
                    groups=groups, quality_flags=flags, layout=layout, operations=ops,
                    collections=colls)
        return report.render_html(plan)

    def test_header_shows_the_choices(self):
        html = self._html(Settings(keep_policy="smallest", quality_tags=False))
        self.assertIn('<p class="facts choices">Your choices: Duplicates: keep the smallest file',
                      html)
        self.assertIn("no picture quality in names", html)

    def test_4k_removed_by_policy_is_explained(self):
        html = self._html(Settings(keep_policy="lowest"))
        self.assertIn("so the 4K copy is marked REMOVE", html)
        html = self._html(Settings())
        self.assertIn("The 1080p copy is marked REMOVE until you decide.", html)
        self.assertNotIn("so the 4K copy is marked REMOVE", html)


if __name__ == "__main__":
    unittest.main()
