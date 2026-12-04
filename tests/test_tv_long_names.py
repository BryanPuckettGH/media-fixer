"""Long show names never hang the TV scan and never give two files the same name.

A show name long enough that the file name has to be cut used to cut off the
" (2)" clash number too, so the clash loop in tv/plan.py tried " (2)", " (3)" ...
forever at 100 % CPU. Every test runs under an alarm, so a regression fails
instead of stalling the suite.
"""
import signal
import unittest

from plexfixer import names
from plexfixer.tv import parse as P
from plexfixer.tv import plan as plan_mod

from tests.test_tv_plan import MB, make_plan, moves

ASCII_SHOW = ("The Extraordinarily Long Winded Adventures of Captain Bartholomew Fitzgerald "
              "and His Remarkable Crew Across the Seven Seas of Time and Space Again")
CJK_SHOW = "とても長い名前のテレビ番組" * 6 + "あいうえおかきくけこさしすせそ"   # 93 chars, 279 bytes


class _Alarm:
    def __init__(self, seconds):
        self.seconds = seconds

    def __enter__(self):
        def boom(signum, frame):
            raise TimeoutError("the TV plan did not finish in {} s".format(self.seconds))
        self.old = signal.signal(signal.SIGALRM, boom)
        signal.alarm(self.seconds)

    def __exit__(self, *exc):
        signal.alarm(0)
        signal.signal(signal.SIGALRM, self.old)
        return False


def _rows(show, episodes=(1, 2, 3), extra=()):
    rows = [("{0}/Season 1/{0} S01E{1:02d}.mkv".format(show, i), 300 * MB) for i in episodes]
    return rows + list(extra)


def _apply(rows, plan):
    """The listing after the plan's moves (folders are implied by the paths)."""
    m = moves(plan)
    return [(m.get(rel, rel), size) for rel, size in rows]


def _no_opts():
    return plan_mod.TvOptions(probe=False)


def _check_names(test, plan):
    dsts = list(moves(plan).values())
    test.assertEqual(len({d.casefold() for d in dsts}), len(dsts))
    for dst in dsts:
        for part in dst.split("/"):
            test.assertLessEqual(len(part), names.MAX_COMPONENT_CHARS, part)
            test.assertLessEqual(len(part.encode("utf-8")), names.MAX_COMPONENT_BYTES, part)


class LongShowNames(unittest.TestCase):
    def _plan(self, rows):
        with _Alarm(20):
            return make_plan(rows, opts=_no_opts())

    def _check_show(self, show):
        too_long = "{} - s01e01.mkv".format(show)
        self.assertTrue(len(too_long) > names.MAX_COMPONENT_CHARS
                        or len(too_long.encode("utf-8")) > names.MAX_COMPONENT_BYTES)
        rows = _rows(show, extra=[
            ("{0}/Season 1/{0} S01E01.en.srt".format(show), 5_000),
            ("{0}/Season 1/{0} S01E01.fr.srt".format(show), 5_000),
            ("{0}/Season 1/{0} S01E01.en.forced.srt".format(show), 5_000),
            ("{0}/Season 1/{0} S01E01.nfo".format(show), 500),
        ])
        plan = self._plan(rows)
        _check_names(self, plan)
        m = moves(plan)
        eps = [m[r] for r, _ in rows if r.endswith(".mkv")]
        self.assertEqual(len(eps), 3)
        for i, dst in enumerate(eps, 1):
            self.assertIn(" - s01e{:02d}".format(i), dst)
            back = P.parse_episode_name(dst.rsplit("/", 1)[-1], season_known=True)
            self.assertEqual((back.season, back.episodes), (1, [i]))
        stem = eps[0].rsplit("/", 1)[-1][:-len(".mkv")]
        subs = sorted(d.rsplit("/", 1)[-1] for s, d in m.items() if s.endswith(".srt"))
        self.assertEqual(subs, sorted([stem + ".en.srt", stem + ".fr.srt",
                                       stem + ".en.forced.srt"]))
        self.assertIn(stem + ".nfo", [d.rsplit("/", 1)[-1] for d in m.values()])
        # a second scan of the result proposes nothing
        again = self._plan(_apply(rows, plan))
        self.assertEqual(moves(again), {})

    def test_long_ascii_show(self):
        self._check_show(ASCII_SHOW)

    def test_long_cjk_show(self):
        self._check_show(CJK_SHOW)

    def test_long_episode_title_keeps_marker_and_clash_number(self):
        title = "An Episode Title That Goes On " * 6
        rows = [("Show/Season 1/Show S01E01 {}.mkv".format(title.strip()), 300 * MB),
                ("Show/Season 1/Show S01E01 {} v2.mkv".format(title.strip()), 200 * MB),
                ("Show/Season 1/Show S01E01 {} v3.avi".format(title.strip()), 100 * MB)]
        plan = self._plan(rows)
        _check_names(self, plan)
        for dst in moves(plan).values():
            self.assertIn("Show - s01e01 - An Episode", dst)

    def test_episode_file_name_keeps_the_tail(self):
        long_label = "x" * 200
        for clash in (1, 2, 37):
            name = P.episode_file_name(long_label, 1, [2], None, "A Title " * 30, 1, "1080p",
                                       ".mkv", clash=clash)
            self.assertTrue(name.endswith(("" if clash == 1 else " ({})".format(clash))
                                          + " [1080p] - pt1.mkv"), name)
            self.assertIn(" - s01e02", name)
            self.assertTrue(names.component_fits(name, P.SIDECAR_ROOM))
        cjk = P.episode_file_name("番組" * 100, 3, [4, 5], None, None, None, None, ".mkv", clash=2)
        self.assertTrue(cjk.endswith(" - s03e04-e05 (2).mkv"), cjk)
        self.assertLessEqual(len(cjk.encode("utf-8")), names.MAX_COMPONENT_BYTES)

    def test_short_names_are_unchanged(self):
        for args in (("Breaking Bad", 1, [1], None, "Pilot", None, None, ".mkv"),
                     ("Doctor Who (2005)", 0, [1], None, "The Christmas Invasion: Part 1", 2,
                      "4K HDR", ".mkv")):
            for clash in (1, 3):
                self.assertEqual(P.episode_file_name(*args, clash=clash),
                                 names.sanitize_component(P.episode_stem(
                                     *args[:7], clash=clash) + args[7]))


class ClashLoopsAreBounded(unittest.TestCase):
    def test_no_free_name_leaves_the_file_for_review(self):
        rows = [("Show/Season 1/Show S01E01.mkv", 300 * MB)]
        rows += [("Show/Season 1/Show S01E01.{}.srt".format(lang), 5_000)
                 for lang in ("en", "eng", "english", "en-US")]
        old = plan_mod.CLASH_LIMIT
        plan_mod.CLASH_LIMIT = 2
        try:
            with _Alarm(20):
                plan = make_plan(rows, opts=_no_opts())
        finally:
            plan_mod.CLASH_LIMIT = old
        _check_names(self, plan)
        self.assertTrue(any("No free file name" in e for e in plan["summary"]["errors"]))
        subs = [s for s in moves(plan) if s.endswith(".srt")]
        self.assertEqual(len(subs), 2)       # the other two stay where they are


if __name__ == "__main__":
    unittest.main()
