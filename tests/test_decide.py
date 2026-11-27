"""Tests for plexfixer.decide (unittest only).

Run: python3 -m unittest tests/test_decide.py -v
Units are built by hand (scan.py is not used). The real-listing test builds
name-only units from the private listing with a tiny stand-in scanner, prints
statistics for the integrator, and skips when the listing is not present.
"""
import collections
import json
import os
import random
import re
import time
import unittest

from plexfixer import names
from plexfixer.decide import KEEP_1080P_REASON, NOTE_NAME_AMBIGUOUS, decide, strong_group_keys
from plexfixer.fsview import ListingFS, join_rel
from plexfixer.identify import NOTE_NFO_DIFFERENT, identify_units, needs_lookup
from plexfixer.models import (
    FileEntry,
    Kind,
    MovieUnit,
    NfoInfo,
    ProbeInfo,
    Settings,
    to_jsonable,
)
from plexfixer.probe import (
    ERR_CANNOT_RUN,
    ERR_NO_VIDEO,
    ERR_TIMEOUT,
    compute_tier,
    parse_ffprobe_json,
)

HERE = os.path.dirname(os.path.abspath(__file__))
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")
GB = 1024 ** 3
MB = 1024 ** 2


# ---------------------------------------------------------------------------
# Factory helpers
# ---------------------------------------------------------------------------

def make_nfo(imdb=None, tmdb=None, title=None, year=None, set_name=None, edition=None,
             runtime=None):
    return NfoInfo(relpath="x.nfo", title=title, year=year, imdb_id=imdb, tmdb_id=tmdb,
                   runtime_min=runtime, set_name=set_name, edition=edition)


def make_probe(width=1920, height=1080, minutes=100.0, mbps=8.0, ok=True, error=None):
    if not ok:
        return ProbeInfo(ok=False, error=error or "Invalid data found when processing input")
    tier, label = compute_tier(width, height)
    return ProbeInfo(ok=True, width=width, height=height, duration_s=minutes * 60.0,
                     video_codec="h264", bit_rate=int(round(mbps * 1_000_000)) if mbps else None,
                     tier=tier, tier_label=label)


RES = {"2160p": (3840, 1600), "1080p": (1920, 800), "720p": (1280, 544), "480p": (704, 384),
       "240p": (426, 240)}


def make_unit(folder, video=None, size=2 * GB, nfo=None, probe="auto", container=None,
              shared=False, art=(), subs=0, minutes=100.0, mbps=8.0, extra_bytes=0):
    """A MovieUnit for <container>/<folder>/<video>.

    probe="auto" measures the resolution written in the folder name (1080p if none),
    probe=None means "not probed".
    """
    folder_rel = "/".join(p for p in (container, folder) if p)
    video = video or (folder + ".mkv")
    rel = join_rel(folder_rel, video)
    parsed_folder = names.parse_name(folder) if folder else None
    if probe == "auto":
        quality = (parsed_folder.quality if parsed_folder else None) or "1080p"
        probe = make_probe(*RES[quality], minutes=minutes, mbps=mbps)
    artwork = [FileEntry(join_rel(folder_rel, "{}.jpg".format(a)), a + ".jpg", 100_000, 0.0,
                         Kind.ARTWORK, art_type=a) for a in art]
    subtitles = [FileEntry(join_rel(folder_rel, "s{}.srt".format(i)), "s{}.srt".format(i),
                           50_000, 0.0, Kind.SUBTITLE) for i in range(subs)]
    other = [FileEntry(join_rel(folder_rel, "info.txt"), "info.txt", extra_bytes, 0.0,
                       Kind.OTHER)] if extra_bytes else []
    nfos = [FileEntry(join_rel(folder_rel, "movie.nfo"), "movie.nfo", 20_000, 0.0,
                      Kind.NFO)] if nfo else []
    return MovieUnit(
        id=rel, folder_relpath=folder_rel, container_relpath=container,
        videos=[FileEntry(rel, video, size, 0.0, Kind.VIDEO)], artwork=artwork,
        subtitles=subtitles, nfos=nfos, other=other, shared_folder=shared,
        parsed_folder=parsed_folder, parsed_file=names.parse_name(video, is_file=True),
        nfo=nfo, probe=probe)


def run(units, settings=None):
    identities = identify_units(units)
    groups, flags = decide(units, identities, settings or Settings())
    return identities, groups, flags


def dup_groups(groups):
    return [g for g in groups if g.kind == "duplicate"]


def possible_groups(groups):
    return [g for g in groups if g.kind == "possible"]


def actions(group):
    return {m.unit_id: m.action for m in group.members}


def reasons(group):
    return {m.unit_id: m.reason for m in group.members}


def group_of(groups, unit_id):
    found = [g for g in dup_groups(groups) if unit_id in actions(g)]
    return found[0] if found else None


KFP_SET = "Kung Fu Panda Collection"


def kfp_units():
    return [
        make_unit("Kung Fu Panda (2008) 1080p", nfo=make_nfo(
            imdb="tt0441773", tmdb=9502, title="Kung Fu Panda", year=2008, set_name=KFP_SET)),
        make_unit("Kung Fu Panda 2 (2011) 1080p", nfo=make_nfo(
            imdb="tt1302011", tmdb=49444, title="Kung Fu Panda 2", year=2011, set_name=KFP_SET)),
        make_unit("Kung Fu Panda 3 (2016) 1080p", nfo=make_nfo(
            imdb="tt2267968", tmdb=140300, title="Kung Fu Panda 3", year=2016, set_name=KFP_SET),
            mbps=6.0),
        make_unit("Kung Fu Panda 3 (2016) 720p", size=GB, nfo=make_nfo(
            imdb="tt2267968", tmdb=140300, title="Kung Fu Panda 3", year=2016, set_name=KFP_SET),
            mbps=3.0, extra_bytes=1234),
    ]


# ---------------------------------------------------------------------------
# Required cases
# ---------------------------------------------------------------------------

class DuplicateTests(unittest.TestCase):
    def test_kung_fu_panda_sequels_never_merged_and_3_deduplicated(self):
        units = kfp_units()
        _, groups, _ = run(units)
        dups = dup_groups(groups)
        self.assertEqual(len(dups), 1)
        group = dups[0]
        hd, sd = units[2], units[3]
        self.assertEqual(group.group_id, "imdb:tt2267968|")
        self.assertEqual(group.identity_key, "imdb:tt2267968")
        self.assertEqual((group.title, group.year, group.edition), ("Kung Fu Panda 3", 2016, None))
        self.assertEqual(group.status, "auto")
        self.assertEqual(group.flags, [])
        self.assertEqual(group.keeper_id, hd.id)
        self.assertEqual(actions(group), {hd.id: "keep", sd.id: "remove"})
        self.assertEqual(reasons(group)[sd.id], "720p copy; a 1080p copy is kept")
        self.assertEqual(group.reclaim_bytes, sd.all_bytes)
        self.assertEqual(sd.all_bytes, GB + 1234 + 20_000)
        self.assertEqual(possible_groups(groups), [])

    def test_top_gun_4k_rule_default(self):
        nfo = dict(imdb="tt0092099", title="Top Gun", year=1986)
        uhd, hd, sd = (make_unit("Top Gun (1986) " + q, nfo=make_nfo(**nfo))
                       for q in ("2160p", "1080p", "720p"))
        _, groups, _ = run([sd, hd, uhd])
        group = dup_groups(groups)[0]
        self.assertEqual(group.keeper_id, uhd.id)
        self.assertEqual(actions(group), {uhd.id: "keep", hd.id: "remove", sd.id: "remove"})
        self.assertIn("4k_and_1080p", group.flags)
        self.assertEqual(group.status, "review")
        self.assertEqual(reasons(group)[hd.id], "1080p copy; a 4K copy is kept")
        self.assertEqual(reasons(group)[sd.id], "720p copy; a 4K copy is kept")
        self.assertEqual(group.reclaim_bytes, hd.all_bytes + sd.all_bytes)

    def test_top_gun_keep_1080p_with_4k(self):
        nfo = dict(imdb="tt0092099", title="Top Gun", year=1986)
        uhd, hd, sd = (make_unit("Top Gun (1986) " + q, nfo=make_nfo(**nfo))
                       for q in ("2160p", "1080p", "720p"))
        _, groups, _ = run([uhd, hd, sd], Settings(keep_1080p_with_4k=True))
        group = dup_groups(groups)[0]
        self.assertEqual(actions(group), {uhd.id: "keep", hd.id: "keep", sd.id: "remove"})
        self.assertEqual(reasons(group)[hd.id], KEEP_1080P_REASON)
        self.assertIn("4k_and_1080p", group.flags)
        self.assertEqual(group.status, "auto")
        self.assertEqual(group.reclaim_bytes, sd.all_bytes)
        self.assertEqual(group.members[0].unit_id, uhd.id)

    def test_top_gun_4k_only_choice_is_auto(self):
        nfo = dict(imdb="tt0092099", title="Top Gun", year=1986)
        uhd, hd, sd = (make_unit("Top Gun (1986) " + q, nfo=make_nfo(**nfo))
                       for q in ("2160p", "1080p", "720p"))
        _, groups, _ = run([sd, hd, uhd], Settings(four_k_only=True))
        group = dup_groups(groups)[0]
        self.assertEqual(actions(group), {uhd.id: "keep", hd.id: "remove", sd.id: "remove"})
        self.assertIn("4k_and_1080p", group.flags)
        self.assertEqual(group.status, "auto")
        self.assertEqual(group.reclaim_bytes, hd.all_bytes + sd.all_bytes)

    def test_keep_both_wins_over_4k_only(self):
        nfo = dict(imdb="tt0092099", title="Top Gun", year=1986)
        uhd, hd = (make_unit("Top Gun (1986) " + q, nfo=make_nfo(**nfo)) for q in ("2160p", "1080p"))
        _, groups, _ = run([uhd, hd], Settings(keep_1080p_with_4k=True, four_k_only=True))
        group = dup_groups(groups)[0]
        self.assertEqual(actions(group), {uhd.id: "keep", hd.id: "keep"})

    def test_4k_only_still_reviews_for_other_reasons(self):
        nfo = dict(imdb="tt0092099", title="Top Gun", year=1986)
        uhd = make_unit("Top Gun (1986) 2160p", nfo=make_nfo(**nfo))
        hd = make_unit("Top Gun (1986) 1080p", nfo=make_nfo(**nfo))
        uhd.probe.duration_s = 110 * 60
        hd.probe.duration_s = 150 * 60      # very different length: maybe another cut
        _, groups, _ = run([uhd, hd], Settings(four_k_only=True))
        group = dup_groups(groups)[0]
        self.assertIn("duration_mismatch", group.flags)
        self.assertEqual(group.status, "review")

    def test_tie_within_bitrate_tolerance_is_review(self):
        nfo = dict(imdb="tt0268978", title="A Beautiful Mind", year=2001)
        a = make_unit("A Beautiful Mind (2001) 1080p", nfo=make_nfo(**nfo), mbps=9.0, size=5 * GB)
        b = make_unit("A Beautiful Mind (2001) 1080p BluRay", nfo=make_nfo(**nfo), mbps=8.5,
                      size=4 * GB)
        _, groups, _ = run([a, b])
        group = dup_groups(groups)[0]
        self.assertIn("tie", group.flags)
        self.assertEqual(group.status, "review")
        self.assertEqual(group.keeper_id, a.id)  # bigger file
        self.assertIn("bigger file", reasons(group)[b.id])

    def test_clear_bitrate_winner_is_auto(self):
        nfo = dict(imdb="tt0268978", title="A Beautiful Mind", year=2001)
        low = make_unit("A Beautiful Mind (2001) 1080p", nfo=make_nfo(**nfo), mbps=4.1,
                        size=6 * GB)
        high = make_unit("A Beautiful Mind (2001) 1080p BluRay", nfo=make_nfo(**nfo), mbps=9.8,
                         size=5 * GB)
        _, groups, _ = run([low, high])
        group = dup_groups(groups)[0]
        self.assertEqual(group.keeper_id, high.id)
        self.assertEqual(group.status, "auto")
        self.assertEqual(group.flags, [])
        self.assertEqual(reasons(group)[low.id],
                         "same 1080p quality but lower bitrate (4.1 vs 9.8 Mb/s)")

    def test_duration_mismatch(self):
        nfo = dict(imdb="tt0000001", title="Long Film", year=1999)
        short = make_unit("Long Film (1999) 1080p", nfo=make_nfo(**nfo), minutes=120)
        long_ = make_unit("Long Film (1999) 720p", nfo=make_nfo(**nfo), minutes=155)
        _, groups, _ = run([short, long_])
        group = dup_groups(groups)[0]
        self.assertEqual(group.status, "review")
        self.assertIn("duration_mismatch", group.flags)
        self.assertIn("2:35 vs 2:00", reasons(group)[long_.id])

    def test_small_duration_difference_is_fine(self):
        nfo = dict(imdb="tt0000001", title="Long Film", year=1999)
        a = make_unit("Long Film (1999) 1080p", nfo=make_nfo(**nfo), minutes=120)
        b = make_unit("Long Film (1999) 720p", nfo=make_nfo(**nfo), minutes=120.5)
        _, groups, _ = run([a, b])
        self.assertEqual(dup_groups(groups)[0].status, "auto")
        self.assertNotIn("duration_differs", dup_groups(groups)[0].flags)

    def test_few_minutes_difference_needs_a_look(self):
        """Same movie (within the tolerance) but maybe another cut: never automatic."""
        nfo = dict(imdb="tt0000001", title="Long Film", year=1999)
        a = make_unit("Long Film (1999) 1080p", nfo=make_nfo(**nfo), minutes=120)
        b = make_unit("Long Film (1999) 720p", nfo=make_nfo(**nfo), minutes=124.5)
        _, groups, _ = run([a, b])
        group = dup_groups(groups)[0]
        self.assertEqual(actions(group), {a.id: "keep", b.id: "remove"})
        self.assertEqual(group.status, "review")
        self.assertIn("duration_differs", group.flags)
        self.assertNotIn("duration_mismatch", group.flags)

    def test_deadpool_editions_are_not_duplicates(self):
        nfo = dict(imdb="tt5463162", tmdb=383498, title="Deadpool 2", year=2018,
                   set_name="Deadpool Collection")
        theatrical = make_unit("Deadpool 2 (2018) 2160p", nfo=make_nfo(**nfo))
        sdc = make_unit("Deadpool 2 Super Duper Cut (2018) 1080p", nfo=make_nfo(**nfo))
        identities, groups, _ = run([theatrical, sdc])
        self.assertEqual(identities[sdc.id].edition, "Super Duper Cut")
        self.assertEqual(groups, [])
        self.assertIn("another edition of this movie is kept too: Super Duper Cut",
                      identities[theatrical.id].notes)
        self.assertIn("another edition of this movie is kept too: the standard version",
                      identities[sdc.id].notes)

    def test_editions_are_decided_separately(self):
        nfo = dict(imdb="tt5463162", title="Deadpool 2", year=2018)
        t1 = make_unit("Deadpool 2 (2018) 2160p", nfo=make_nfo(**nfo))
        t2 = make_unit("Deadpool 2 (2018) 720p", nfo=make_nfo(**nfo))
        s1 = make_unit("Deadpool 2 Super Duper Cut (2018) 1080p", nfo=make_nfo(**nfo))
        s2 = make_unit("Deadpool 2 Super Duper Cut (2018) 480p", nfo=make_nfo(**nfo))
        _, groups, _ = run([t1, t2, s1, s2])
        dups = dup_groups(groups)
        self.assertEqual([g.group_id for g in dups],
                         ["imdb:tt5463162|", "imdb:tt5463162|Super Duper Cut"])
        self.assertEqual(actions(dups[0]), {t1.id: "keep", t2.id: "remove"})
        self.assertEqual(actions(dups[1]), {s1.id: "keep", s2.id: "remove"})
        self.assertEqual(dups[1].edition, "Super Duper Cut")

    def test_different_nfo_ids_same_folder_name_never_merged(self):
        a = make_unit("The Thing (1982)", nfo=make_nfo(imdb="tt0084787", title="The Thing",
                                                       year=1982), container="Horror")
        b = make_unit("The Thing (1982)", nfo=make_nfo(imdb="tt9999999", title="The Thing",
                                                       year=1982), container="Sci-Fi")
        _, groups, _ = run([a, b])
        self.assertEqual(groups, [])

    def test_name_only_unit_joins_the_nfo_group(self):
        nfo_unit = make_unit("Kung Fu Panda 3 (2016) 1080p", nfo=make_nfo(
            imdb="tt2267968", title="Kung Fu Panda 3", year=2016))
        name_unit = make_unit("Kung Fu Panda 3 (2016) 720p")
        identities, groups, _ = run([nfo_unit, name_unit])
        self.assertEqual(identities[name_unit.id].key, "name:kung fu panda 3|2016")
        group = dup_groups(groups)[0]
        self.assertEqual(group.identity_key, "imdb:tt2267968")
        self.assertEqual(actions(group), {nfo_unit.id: "keep", name_unit.id: "remove"})
        self.assertEqual(group.status, "review")  # matched by name only
        self.assertEqual(group.title, "Kung Fu Panda 3")

    def test_name_only_unit_with_two_matching_nfo_groups_joins_neither(self):
        a = make_unit("Kung Fu Panda 3 (2016) 1080p", nfo=make_nfo(
            imdb="tt2267968", title="Kung Fu Panda 3", year=2016))
        b = make_unit("Kung Fu Panda 3 (2016) 2160p", nfo=make_nfo(
            imdb="tt7777777", title="Kung Fu Panda 3", year=2016))
        name_unit = make_unit("Kung Fu Panda 3 (2016) 720p")
        identities, groups, _ = run([a, b, name_unit])
        self.assertEqual(dup_groups(groups), [])
        self.assertIn(NOTE_NAME_AMBIGUOUS, identities[name_unit.id].notes)
        for g in groups:
            self.assertTrue(all(m.action == "review" for m in g.members))

    def test_nfo_for_a_different_movie_makes_the_group_review(self):
        wrong = make_unit("Overboard (2018)", nfo=make_nfo(imdb="tt0332280", title="The Notebook",
                                                           year=2004))
        right = make_unit("The Notebook (2004) 720p", nfo=make_nfo(
            imdb="tt0332280", title="The Notebook", year=2004))
        identities, groups, _ = run([wrong, right])
        self.assertIn(NOTE_NFO_DIFFERENT, identities[wrong.id].notes)
        self.assertEqual(identities[wrong.id].confidence, "medium")
        group = dup_groups(groups)[0]
        self.assertEqual(group.status, "review")
        self.assertEqual(group.title, "The Notebook")

    def test_folder_name_of_suspect_nfo_is_not_an_alias(self):
        wrong = make_unit("Overboard (2018) 1080p", nfo=make_nfo(
            imdb="tt0332280", title="The Notebook", year=2004))
        overboard = make_unit("Overboard (2018) 720p")
        _, groups, _ = run([wrong, overboard])
        self.assertEqual(dup_groups(groups), [])

    def test_unreadable_member_is_never_kept(self):
        nfo = dict(imdb="tt0000002", title="Broken", year=2010)
        broken = make_unit("Broken (2010) 2160p", nfo=make_nfo(**nfo), probe=make_probe(ok=False),
                           size=8 * GB)
        fine = make_unit("Broken (2010) 720p", nfo=make_nfo(**nfo))
        _, groups, flags = run([broken, fine])
        group = dup_groups(groups)[0]
        self.assertEqual(group.keeper_id, fine.id)
        self.assertEqual(actions(group)[broken.id], "remove")
        self.assertEqual(reasons(group)[broken.id], "unreadable file; a readable copy is kept")
        self.assertIn("unreadable_member", group.flags)
        self.assertEqual(group.status, "review")
        self.assertEqual([(f.unit_id, f.problem, f.suggested_action) for f in flags],
                         [(broken.id, "unreadable", "review")])
        self.assertIn("Invalid data", flags[0].detail)

    def test_all_copies_unreadable(self):
        nfo = dict(imdb="tt0000002", title="Broken", year=2010)
        a = make_unit("Broken (2010) 2160p", nfo=make_nfo(**nfo), probe=make_probe(ok=False))
        b = make_unit("Broken (2010) 720p", nfo=make_nfo(**nfo), probe=make_probe(ok=False))
        _, groups, _ = run([a, b])
        group = dup_groups(groups)[0]
        self.assertEqual(sorted(actions(group).values()), ["keep", "review"])
        self.assertEqual(group.reclaim_bytes, 0)
        self.assertEqual(group.status, "review")

    def test_not_probed_uses_name_tier(self):
        nfo = dict(imdb="tt0000003", title="Unchecked", year=2012)
        hd = make_unit("Unchecked (2012) 1080p", nfo=make_nfo(**nfo), probe=None, size=GB)
        sd = make_unit("Unchecked (2012) 720p", nfo=make_nfo(**nfo), probe=None, size=3 * GB)
        _, groups, flags = run([hd, sd])
        group = dup_groups(groups)[0]
        self.assertEqual(group.keeper_id, hd.id)
        self.assertIn("not_probed", group.flags)
        self.assertEqual(group.status, "review")
        self.assertTrue(reasons(group)[sd.id].startswith("720p copy; a 1080p copy is kept"))
        self.assertIn("not checked", reasons(group)[sd.id])
        self.assertEqual(flags, [])

    def test_timeout_and_missing_ffprobe_count_as_not_probed(self):
        nfo = dict(imdb="tt0000004", title="Slow", year=2013)
        uhd = make_unit("Slow (2013) 2160p", nfo=make_nfo(**nfo),
                        probe=make_probe(ok=False, error=ERR_TIMEOUT + " after 60 s"))
        hd = make_unit("Slow (2013) 1080p", nfo=make_nfo(**nfo))
        cant = make_unit("Slow (2013) 720p", nfo=make_nfo(**nfo),
                         probe=make_probe(ok=False, error=ERR_CANNOT_RUN + ": not found"))
        _, groups, flags = run([uhd, hd, cant])
        group = dup_groups(groups)[0]
        self.assertEqual(group.keeper_id, uhd.id)  # by its name, not "unreadable"
        self.assertIn("not_probed", group.flags)
        self.assertNotIn("unreadable_member", group.flags)
        self.assertEqual([(f.unit_id, f.problem) for f in flags], [(uhd.id, "unreadable")])
        self.assertIn("took too long", flags[0].detail)

    def test_tmdb_only_unit_joins_imdb_group(self):
        a = make_unit("Top Gun (1986) 1080p", nfo=make_nfo(imdb="tt0092099", tmdb=744,
                                                           title="Top Gun", year=1986))
        b = make_unit("Top Gun (1986) 720p", nfo=make_nfo(tmdb=744, title="Top Gun", year=1986))
        _, groups, _ = run([a, b])
        group = dup_groups(groups)[0]
        self.assertEqual(group.identity_key, "imdb:tt0092099")
        self.assertEqual(actions(group), {a.id: "keep", b.id: "remove"})

    def test_tie_broken_by_completeness_is_auto(self):
        nfo = dict(imdb="tt0268978", title="A Beautiful Mind", year=2001)
        bare = make_unit("A Beautiful Mind (2001) 1080p", nfo=make_nfo(**nfo), mbps=9.0,
                         size=6 * GB)
        full = make_unit("A Beautiful Mind (2001) 1080p BluRay", nfo=make_nfo(**nfo), mbps=8.8,
                         art=("poster", "fanart", "clearlogo"), subs=1, size=5 * GB)
        _, groups, _ = run([bare, full])
        group = dup_groups(groups)[0]
        self.assertEqual(group.keeper_id, full.id)
        self.assertEqual(group.flags, ["tie"])
        self.assertEqual(group.status, "auto")
        self.assertIn("more artwork", reasons(group)[bare.id])

    def test_tie_broken_by_path_only(self):
        nfo = dict(imdb="tt0268978", title="A Beautiful Mind", year=2001)
        a = make_unit("A Beautiful Mind (2001) 1080p", nfo=make_nfo(**nfo))
        b = make_unit("A Beautiful Mind (2001) 1080p", nfo=make_nfo(**nfo), container="Drama")
        _, groups, _ = run([b, a])
        group = dup_groups(groups)[0]
        self.assertEqual(group.keeper_id, a.id)  # shorter path
        self.assertEqual(group.status, "review")
        self.assertIn("folder name", reasons(group)[b.id])


class PossibleDuplicateTests(unittest.TestCase):
    def test_iron_man_1_vs_iron_man(self):
        nfo_unit = make_unit("Iron Man (2008) 1080p", nfo=make_nfo(
            imdb="tt0371746", title="Iron Man", year=2008), minutes=126)
        name_unit = make_unit("Iron Man 1 (2008)", minutes=126.5)
        _, groups, _ = run([nfo_unit, name_unit])
        self.assertEqual(dup_groups(groups), [])
        poss = possible_groups(groups)
        self.assertEqual(len(poss), 1)
        group = poss[0]
        self.assertEqual(group.kind, "possible")
        self.assertEqual(group.status, "review")
        self.assertEqual(set(actions(group).values()), {"review"})
        self.assertEqual(group.reclaim_bytes, 0)
        self.assertIsNone(group.keeper_id)
        first, second = sorted([nfo_unit.id, name_unit.id])
        self.assertEqual(group.group_id,
                         "imdb:tt0371746||possible|{}|{}".format(first, second))
        self.assertEqual(group.title, "Iron Man")
        self.assertIn("name, year and length", group.members[0].reason)

    def test_different_lengths_are_not_possible_duplicates(self):
        nfo_unit = make_unit("Iron Man (2008) 1080p", nfo=make_nfo(
            imdb="tt0371746", title="Iron Man", year=2008), minutes=126)
        name_unit = make_unit("Iron Man 1 (2008)", minutes=90)
        _, groups, _ = run([nfo_unit, name_unit])
        self.assertEqual(groups, [])

    def test_sequels_never_paired(self):
        a = make_unit("Kung Fu Panda (2008) 1080p", minutes=92)
        b = make_unit("Kung Fu Panda 2 (2011) 1080p", minutes=91)
        c = make_unit("Kung Fu Panda 2 (2009) 1080p", minutes=91)  # even with a close year
        _, groups, _ = run([a, b, c])
        pairs = [set(actions(g)) for g in possible_groups(groups)]
        self.assertNotIn({a.id, b.id}, pairs)
        self.assertNotIn({a.id, c.id}, pairs)

    def test_different_nfo_ids_never_paired(self):
        a = make_unit("Iron Man (2008) 1080p", nfo=make_nfo(imdb="tt0371746", title="Iron Man",
                                                            year=2008))
        b = make_unit("Iron Man 1 (2008) 720p", nfo=make_nfo(imdb="tt1111111", title="Iron Man 1",
                                                             year=2008))
        _, groups, _ = run([a, b])
        self.assertEqual(groups, [])

    def test_missing_year_needs_matching_length(self):
        nfo_unit = make_unit("Pixels (2015) 720p", nfo=make_nfo(
            imdb="tt2120120", title="Pixels", year=2015), minutes=105)
        same_length = make_unit("Pixels 1080p", minutes=105.5)
        _, groups, _ = run([nfo_unit, same_length])
        self.assertEqual(len(possible_groups(groups)), 1)
        unknown_length = make_unit("Pixels 1080p", probe=None)
        _, groups, _ = run([nfo_unit, unknown_length])
        self.assertEqual(possible_groups(groups), [])

    def test_leading_year_title_can_pair(self):
        nfo_unit = make_unit("Tomb Raider (2018) 2160p", nfo=make_nfo(
            imdb="tt1365519", title="Tomb Raider", year=2018), minutes=118)
        tomb = make_unit("2018 Tomb Raider 1080p", minutes=118)
        _, groups, _ = run([nfo_unit, tomb])
        poss = possible_groups(groups)
        self.assertEqual(len(poss), 1)
        self.assertEqual(set(actions(poss[0])), {nfo_unit.id, tomb.id})

    def test_one_card_per_pair_of_movies(self):
        nfo = dict(imdb="tt0371746", title="Iron Man", year=2008)
        a = make_unit("Iron Man (2008) 1080p", nfo=make_nfo(**nfo), minutes=126)
        b = make_unit("Iron Man (2008) 720p", nfo=make_nfo(**nfo), minutes=126)
        name_unit = make_unit("Iron Man 1 (2008)", minutes=126)
        _, groups, _ = run([a, b, name_unit])
        poss = possible_groups(groups)
        self.assertEqual(len(poss), 1)
        self.assertEqual(set(actions(poss[0])), {a.id, name_unit.id})  # the kept copy

    def test_editions_of_the_same_movie_are_not_possible_duplicates(self):
        nfo = dict(imdb="tt5463162", title="Deadpool 2", year=2018)
        theatrical = make_unit("Deadpool 2 (2018) 1080p", nfo=make_nfo(**nfo))
        sdc = make_unit("Deadpool 2 Super Duper Cut (2018) 1080p")
        _, groups, _ = run([theatrical, sdc])
        self.assertEqual(groups, [])


class QualityFlagTests(unittest.TestCase):
    def test_very_low_resolution_alone_is_replace(self):
        unit = make_unit("Old Movie (1950)", probe=make_probe(426, 240))
        _, _, flags = run([unit])
        self.assertEqual([(f.problem, f.suggested_action) for f in flags],
                         [("very_low_resolution", "replace")])
        self.assertIn("426x240", flags[0].detail)
        self.assertIn("240p", flags[0].detail)

    def test_very_low_resolution_with_better_copy_is_remove(self):
        nfo = dict(imdb="tt0000005", title="Old Movie", year=1950)
        low = make_unit("Old Movie (1950)", nfo=make_nfo(**nfo), probe=make_probe(426, 240))
        hd = make_unit("Old Movie (1950) 1080p", nfo=make_nfo(**nfo))
        _, groups, flags = run([low, hd])
        self.assertEqual([(f.unit_id, f.problem, f.suggested_action) for f in flags],
                         [(low.id, "very_low_resolution", "remove")])
        self.assertEqual(actions(group_of(groups, low.id))[low.id], "remove")

    def test_480p_is_not_very_low(self):
        unit = make_unit("Old Movie (1950) 480p")
        self.assertEqual(run([unit])[2], [])
        self.assertEqual(run([unit], Settings(min_tier=720))[2][0].problem, "very_low_resolution")

    def test_unreadable_and_no_video_stream(self):
        broken = make_unit("Broken (2010)", probe=make_probe(ok=False))
        empty = make_unit("Empty (2011)", probe=make_probe(ok=False, error=ERR_NO_VIDEO))
        real = make_unit("Audio Only (2012)", probe=parse_ffprobe_json(
            {"streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2}],
             "format": {"format_name": "matroska,webm", "duration": "5400.0"}}))
        sizeless = make_unit("No Size (2013)", probe=parse_ffprobe_json(
            {"streams": [{"codec_type": "video", "codec_name": "h264", "width": 0, "height": 0}],
             "format": {"format_name": "matroska,webm", "duration": "5400.0"}}))
        _, _, flags = run([broken, empty, real, sizeless])
        self.assertEqual(sorted((f.unit_id, f.problem) for f in flags),
                         sorted([(broken.id, "unreadable"), (empty.id, "no_video_stream"),
                                 (real.id, "no_video_stream"), (sizeless.id, "no_video_stream")]))

    def test_suspected_sample(self):
        tiny = make_unit("Tiny (2015)", size=30 * MB, probe=make_probe(minutes=2))
        _, _, flags = run([tiny])
        self.assertEqual([(f.problem, f.suggested_action) for f in flags],
                         [("suspected_sample", "review")])
        self.assertIn("30 MB", flags[0].detail)
        self.assertIn("2 minutes", flags[0].detail)

    def test_tiny_video_without_length(self):
        tiny = make_unit("Tiny (2015)", size=30 * MB, probe=None)
        _, _, flags = run([tiny])
        self.assertEqual([f.problem for f in flags], ["tiny_video"])

    def test_unknown_size_is_not_tiny(self):
        unit = make_unit("Unknown Size (2015)", size=-1, probe=None)
        self.assertEqual(run([unit])[2], [])

    def test_small_sizes_read_well(self):
        empty = make_unit("Empty File (2015)", size=0, probe=None)
        small = make_unit("Small File (2015)", size=300 * 1024, probe=None)
        details = {f.unit_id: f.detail for f in run([empty, small])[2]}
        self.assertIn("only 0 bytes", details[empty.id])
        self.assertIn("only 300 KB", details[small.id])

    def test_unreadable_file_is_not_also_tiny(self):
        broken = make_unit("Broken (2015)", size=1024, probe=make_probe(ok=False))
        self.assertEqual([f.problem for f in run([broken])[2]], ["unreadable"])

    def test_flags_are_sorted_by_unit_then_problem(self):
        a = make_unit("B Movie (2015)", size=30 * MB, probe=make_probe(426, 240, minutes=3))
        b = make_unit("A Movie (2015)", probe=make_probe(ok=False))
        flags = run([a, b])[2]
        self.assertEqual([(f.unit_id, f.problem) for f in flags],
                         [(b.id, "unreadable"), (a.id, "very_low_resolution"),
                          (a.id, "suspected_sample")])


class IdentifyIntegrationTests(unittest.TestCase):
    def test_collections_from_identify(self):
        units = kfp_units()
        identities = identify_units(units)
        self.assertEqual({identities[u.id].collection for u in units}, {"Kung Fu Panda"})
        hp = make_unit("Harry Potter And The Goblet Of Fire (2005) [2160p] [4K] [BluRay] [5.1] "
                       "[YTS.MX]", container="Harry Potter ")
        self.assertEqual(identify_units([hp])[hp.id].collection, "Harry Potter")

    def test_needs_lookup_lists_tomb_raider(self):
        tomb = make_unit("2018 Tomb Raider 1080p")
        units = kfp_units() + [tomb]
        self.assertEqual(needs_lookup(units, identify_units(units)), [tomb.id])

    def test_strong_group_keys(self):
        nfo_unit = make_unit("Kung Fu Panda 3 (2016) 1080p", nfo=make_nfo(
            imdb="tt2267968", title="Kung Fu Panda 3", year=2016))
        name_unit = make_unit("Kung Fu Panda 3 (2016) 720p")
        units = [nfo_unit, name_unit]
        keys = strong_group_keys(units, identify_units(units))
        self.assertEqual(keys, {nfo_unit.id: "imdb:tt2267968", name_unit.id: "imdb:tt2267968"})

    def test_missing_identity_does_not_crash(self):
        units = kfp_units()
        identities = identify_units(units)
        del identities[units[3].id]
        groups, _ = decide(units, identities, Settings())
        self.assertEqual(dup_groups(groups), [])


# ---------------------------------------------------------------------------
# Determinism and scale
# ---------------------------------------------------------------------------

_WORDS = ("Night Day Love War Star Dark Iron Man Panda Kung Fu Top Gun Storm River Moon Sun "
          "King Queen Ghost Fire Ice Blood Road Last First Lost City Dream Heart Black White "
          "Red Blue Green Gold Silver Shadow Light House Hill Ocean Sky Wolf Tiger Dragon").split()


def synthetic_units(count, seed=7):
    """`count` units: ~70 % with .nfo ids, duplicates, editions, name-only and junk-ish copies."""
    rng = random.Random(seed)
    units = []
    movie = 0
    while len(units) < count:
        movie += 1
        title = " ".join(rng.sample(_WORDS, rng.randint(1, 3)))
        if rng.random() < 0.15:
            title += " " + str(rng.randint(2, 4))
        year = rng.randint(1960, 2024)
        imdb = "tt{:07d}".format(movie)
        minutes = rng.randint(80, 170)
        copies = rng.choice((1, 1, 1, 2, 2, 3))
        for i in range(copies):
            quality = rng.choice(("2160p", "1080p", "1080p", "720p", "480p"))
            has_nfo = rng.random() < 0.7
            folder = "{} ({}) {}{}".format(title, year, quality, " v{}".format(i) if i else "")
            if rng.random() < 0.05:
                folder = "{} {}".format(title, quality)  # no year
            edition = "Extended" if rng.random() < 0.05 else None
            if edition:
                folder = folder.replace(")", ") Extended", 1)
            probe = "auto"
            roll = rng.random()
            if roll < 0.03:
                probe = None
            elif roll < 0.05:
                probe = make_probe(ok=False)
            elif roll < 0.07:
                probe = make_probe(426, 240, minutes=minutes)
            nfo = make_nfo(imdb=imdb, title=title, year=year, runtime=minutes,
                           set_name=(title.split()[0] + " Collection") if rng.random() < 0.3
                           else None) if has_nfo else None
            units.append(make_unit(folder, nfo=nfo, probe=probe, minutes=minutes,
                                   mbps=rng.uniform(2, 20), size=rng.randint(1, 20) * GB,
                                   art=tuple(rng.sample(("poster", "fanart", "banner"),
                                                        rng.randint(0, 3)))))
    return units[:count]


class DeterminismAndScaleTests(unittest.TestCase):
    def test_shuffled_input_gives_identical_output(self):
        units = synthetic_units(400, seed=3)
        base_identities, groups, flags = run(units)  # identities include decide's notes
        baseline = json.dumps(to_jsonable([groups, flags]), sort_keys=True)
        baseline_ids = json.dumps(to_jsonable(base_identities), sort_keys=True)
        for seed in (1, 2):
            shuffled = list(units)
            random.Random(seed).shuffle(shuffled)
            identities = identify_units(shuffled)
            groups2, flags2 = decide(shuffled, identities, Settings())
            self.assertEqual(json.dumps(to_jsonable([groups2, flags2]), sort_keys=True), baseline)
            self.assertEqual(json.dumps(to_jsonable(identities), sort_keys=True), baseline_ids)
        self.assertTrue(dup_groups(groups))
        self.assertTrue(possible_groups(groups))
        self.assertTrue(flags)
        self.assertTrue(any(i.notes for i in base_identities.values()))

    def test_calling_decide_twice_gives_the_same_result(self):
        units = synthetic_units(200, seed=5)
        identities = identify_units(units)
        first = to_jsonable(decide(units, identities, Settings()))
        notes = to_jsonable(identities)
        second = to_jsonable(decide(units, identities, Settings()))
        self.assertEqual(first, second)
        self.assertEqual(notes, to_jsonable(identities))  # notes are never added twice

    def test_2000_units_in_under_5_seconds(self):
        units = synthetic_units(2000)
        start = time.perf_counter()
        identities = identify_units(units)
        groups, flags = decide(units, identities, Settings())
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 5.0)
        kinds = collections.Counter(g.kind for g in groups)
        print("\n[scale] 2000 synthetic units: {:.2f} s, {} duplicate groups, {} possible, "
              "{} quality flags".format(elapsed, kinds["duplicate"], kinds["possible"],
                                        len(flags)))
        self.assertGreater(kinds["duplicate"], 50)
        for group in groups:
            self.assertGreaterEqual(len(group.members), 2)
            if group.kind == "duplicate":
                self.assertEqual(sum(1 for m in group.members if m.unit_id == group.keeper_id), 1)
                self.assertEqual(actions(group)[group.keeper_id], "keep")


# ---------------------------------------------------------------------------
# Real listing (names only: the .nfo contents are not in the listing)
# ---------------------------------------------------------------------------

def _classify(name, size, sub):
    kind, extra = names.classify_file(name, size, sub)
    return kind


def _mini_scan(fs, settings):
    """A tiny stand-in for scan.py: one unit per main video (cd1/cd2 parts merged).

    Folders with main videos are movie folders; their sub-folders are not
    descended into. Folders without videos are descended into (collections).
    """
    skip = [re.compile(p) for p in settings.skip_dir_patterns]
    units = []

    def walk(rel):
        entries = fs.listdir(rel)
        files = [e for e in entries if not e.is_dir]
        videos = [e for e in files if _classify(e.name, e.size, None) == Kind.VIDEO]
        if videos:
            units.extend(_units_for_folder(rel, files, videos))
            return
        for entry in entries:
            if entry.is_dir and not any(p.search(entry.name) for p in skip):
                walk(join_rel(rel, entry.name))

    walk("")
    return sorted(units, key=lambda u: u.id)


def _units_for_folder(rel, files, videos):
    by_stem = collections.OrderedDict()
    for video in sorted(videos, key=lambda e: e.name):
        base, _ = names.strip_part_marker(names.split_known_ext(video.name)[0])
        by_stem.setdefault(base.casefold(), []).append(video)
    shared = len(by_stem) > 1 or rel == ""
    parent = rel.rsplit("/", 1)[0] if "/" in rel else None
    folder_name = rel.rsplit("/", 1)[-1] if rel else ""
    out = []
    for base, vids in by_stem.items():
        entries = [FileEntry(join_rel(rel, v.name), v.name, v.size, v.mtime, Kind.VIDEO)
                   for v in vids]
        mine = [f for f in files if shared is False or f.name.casefold().startswith(base)]
        artwork = [FileEntry(join_rel(rel, f.name), f.name, f.size, f.mtime, Kind.ARTWORK,
                             art_type=names.art_type(f.name))
                   for f in mine if _classify(f.name, f.size, None) == Kind.ARTWORK]
        nfos = [FileEntry(join_rel(rel, f.name), f.name, f.size, f.mtime, Kind.NFO)
                for f in mine if _classify(f.name, f.size, None) == Kind.NFO]
        out.append(MovieUnit(
            id=entries[0].relpath, folder_relpath=rel, container_relpath=parent,
            videos=entries, artwork=artwork, nfos=nfos, shared_folder=shared,
            parsed_folder=names.parse_name(folder_name) if folder_name else None,
            parsed_file=names.parse_name(vids[0].name, is_file=True)))
    return out


class RealListingTests(unittest.TestCase):
    def test_real_listing_stats(self):
        if not os.path.exists(REAL_LISTING):
            self.skipTest("private real listing not present")
        fs = ListingFS.from_tsv(REAL_LISTING)
        settings = Settings()
        units = _mini_scan(fs, settings)
        start = time.perf_counter()
        identities = identify_units(units)
        groups, flags = decide(units, identities, settings)
        elapsed = time.perf_counter() - start
        lookup = needs_lookup(units, identities)

        key_kinds = collections.Counter(i.key.split(":", 1)[0] for i in identities.values())
        dups = dup_groups(groups)
        poss = possible_groups(groups)
        collections_found = collections.Counter(i.collection for i in identities.values()
                                                if i.collection)
        with_nfo_file = sum(1 for u in units if u.nfos)
        print("\n[real listing, names only] {} units ({} with an .nfo file, not read here) "
              "in {:.2f} s".format(len(units), with_nfo_file, elapsed))
        print("  identity keys: {}".format(dict(sorted(key_kinds.items()))))
        print("  duplicate groups by name: {} ({} copies to remove), possible: {}".format(
            len(dups), sum(1 for g in dups for m in g.members if m.action == "remove"),
            len(poss)))
        print("  needs lookup: {}; collections from folders: {}".format(
            len(lookup), dict(sorted(collections_found.items()))))
        for group in dups[:12]:
            print("    dup {!r} ({}) -> {}".format(group.title, group.year, [
                (m.unit_id.split("/")[0][:45], m.action) for m in group.members]))
        for group in poss[:8]:
            print("    possible {!r}: {}".format(group.title, [
                m.unit_id.split("/")[0][:45] for m in group.members]))

        self.assertGreater(len(units), 1500)
        self.assertLess(elapsed, 10.0)
        self.assertEqual(collections_found.get("Harry Potter", 0) >= 8, True)
        self.assertNotIn("Plex Versions", collections_found)
        for unit in units:
            if unit.container_relpath == "X-Men":
                self.assertEqual(identities[unit.id].collection, "X-Men")
        # names only, nothing was probed: every duplicate group needs a look
        self.assertTrue(all(g.status == "review" for g in groups))
        # deterministic on the real shape too
        shuffled = list(units)
        random.Random(11).shuffle(shuffled)
        again = decide(shuffled, identify_units(shuffled), settings)
        self.assertEqual(to_jsonable(again), to_jsonable((groups, flags)))


if __name__ == "__main__":
    unittest.main()
