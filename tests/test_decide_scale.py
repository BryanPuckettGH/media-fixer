"""The possible-duplicate search stays fast on big libraries and gives the same answer.

10,000 phone clips (IMG_0001.mov ...) used to take minutes and gigabytes: every
clip shares the word "img" with every other, so all ~50 million pairs were built,
sorted and scored. The search is now blocked by year (one apart at most) or, for
names without a year, by length, and a word shared by too many units is skipped.
"""
import json
import random
import signal
import time
import unittest
from unittest import mock

from plexfixer import decide as decide_mod
from plexfixer.decide import decide
from plexfixer.identify import identify_units
from plexfixer.models import Settings, to_jsonable

from tests.test_decide import make_probe, make_unit, synthetic_units


def _reference_pairs(copies, keys, variants, settings=None, progress=None):
    """The old, unblocked search: every pair that shares a word (slow but complete)."""
    index = {}
    for uid, items in variants.items():
        for norm, _ in items:
            for token in decide_mod._sim_tokens(norm):
                index.setdefault(token, set()).add(uid)
    pairs = set()
    for uid in sorted(copies):
        if copies[uid].has_ids:
            continue
        near = set()
        for norm, _ in variants[uid]:
            for token in decide_mod._sim_tokens(norm):
                near |= index.get(token, set())
        for other in near:
            if other != uid and keys[other] != keys[uid]:
                pairs.add((min(uid, other), max(uid, other)))
    return sorted(pairs)


def _result(units, settings, reference=False):
    identities = identify_units(units)
    if reference:
        with mock.patch.object(decide_mod, "_candidate_pairs", _reference_pairs):
            out = decide(units, identities, settings)
    else:
        out = decide(units, identities, settings)
    return json.dumps(to_jsonable([out, identities]), sort_keys=True)


def _clips(count, probed):
    return [make_unit("Home Videos", video="IMG_{:04d}.mov".format(i), shared=True,
                      probe=make_probe(minutes=1 + (i % 50) * 0.05) if probed else None)
            for i in range(count)]


def _mixed_units(seed):
    """Years one apart, missing years, missing lengths and lengths at the tolerance edge."""
    rng = random.Random(seed)
    units = []
    for i in range(160):
        year = rng.choice([None, 1999, 2000, 2001, 2003])
        name = rng.choice(["Iron Man", "Iron Man 1", "Iron Men", "Pixels", "Pixel",
                           "Tomb Raider", "2018 Tomb Raider"])
        folder = "{} ({})".format(name, year) if year else name
        probe = None if rng.random() < 0.2 else make_probe(
            minutes=rng.choice([100, 102, 104.9, 105, 106, 110]))
        units.append(make_unit(folder, video="v{}.mkv".format(i), probe=probe,
                               container="c{}".format(i)))
    return units


class _Alarm:
    def __init__(self, seconds):
        self.seconds = seconds

    def __enter__(self):
        def boom(signum, frame):
            raise TimeoutError("decide did not finish in {} s".format(self.seconds))
        self.old = signal.signal(signal.SIGALRM, boom)
        signal.alarm(self.seconds)

    def __exit__(self, *exc):
        signal.alarm(0)
        signal.signal(signal.SIGALRM, self.old)
        return False


class SameAnswerAsTheFullSearch(unittest.TestCase):
    def test_synthetic_libraries(self):
        for seed in (1, 3, 7):
            units = synthetic_units(1200, seed=seed)
            self.assertEqual(_result(units, Settings()),
                             _result(units, Settings(), reference=True), seed)

    def test_years_lengths_and_tolerance_edges(self):
        for settings in (Settings(), Settings(duration_tolerance_pct=0.0),
                         Settings(duration_tolerance_pct=0.5, duration_tolerance_s=600)):
            for seed in (2, 5):
                units = _mixed_units(seed)
                self.assertEqual(_result(units, settings),
                                 _result(units, settings, reference=True))

    def test_yearless_names_with_lengths(self):
        rng = random.Random(4)
        units = [make_unit("Night Wolf {}".format(i % 5 or "").strip(),
                           video="Night Wolf v{}.mkv".format(i), container="c{}".format(i),
                           minutes=90 + rng.random() * 3) for i in range(120)]
        self.assertEqual(_result(units, Settings()),
                         _result(units, Settings(), reference=True))


class BigLibraries(unittest.TestCase):
    def _run(self, units):
        scored = []
        real = decide_mod._pair_score

        def counting(*args, **kwargs):
            scored.append(1)
            return real(*args, **kwargs)
        calls = []
        identities = identify_units(units)
        start = time.perf_counter()
        with _Alarm(60), mock.patch.object(decide_mod, "_pair_score", counting):
            groups, _ = decide(units, identities, Settings(),
                               progress=lambda done, total: calls.append((done, total)))
        return groups, len(scored), calls, time.perf_counter() - start

    def test_10000_clips_without_lengths(self):
        groups, scored, calls, elapsed = self._run(_clips(10_000, probed=False))
        self.assertLess(scored, 20_000)
        self.assertLess(elapsed, 15.0)
        self.assertEqual(calls[-1], (10_000, 10_000))
        self.assertGreaterEqual(len(calls), 10)
        self.assertEqual([d for d, _ in calls], sorted(d for d, _ in calls))

    def test_10000_clips_with_matching_lengths(self):
        groups, scored, calls, elapsed = self._run(_clips(10_000, probed=True))
        self.assertLess(scored, 20_000)
        self.assertLess(elapsed, 15.0)
        self.assertEqual(calls[-1], (10_000, 10_000))

    def test_pairs_are_streamed_one_at_a_time(self):
        units = synthetic_units(300, seed=2)
        identities = identify_units(units)
        copies = decide_mod._build_copies(units, identities)
        keys = decide_mod._strong_keys(copies)
        variants = {uid: decide_mod._name_variants(c) for uid, c in copies.items()}
        pairs = decide_mod._candidate_pairs(copies, keys, variants, Settings())
        self.assertFalse(isinstance(pairs, (list, set, tuple)))
        seen = list(pairs)
        self.assertEqual(len(seen), len(set(seen)))
        self.assertTrue(all(a < b for a, b in seen))


if __name__ == "__main__":
    unittest.main()
