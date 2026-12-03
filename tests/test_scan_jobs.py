"""Thread-pool waiting (plexfixer.jobs) used by the scan, ffprobe and the health check.

The old loop called concurrent.futures.wait(FIRST_COMPLETED) over every pending
future again and again, which is quadratic in the number of folders. These tests
check that the results are exactly the same with 1 and 8 reader threads (the
plan's scan, operations, layout and groups match byte for byte), that waiting
is not quadratic any more, and that ffprobe / health results still come back in
job order.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from plexfixer import cli
from plexfixer import health as health_mod
from plexfixer import probe as probe_mod
from plexfixer import report as report_mod
from plexfixer import scan as scan_mod
from plexfixer.fsview import RealFS
from plexfixer.jobs import iter_finished
from plexfixer.models import ProbeInfo, Settings, to_jsonable

TITLES = ["Alien", "Heat", "Ronin", "Fargo", "Arrival", "Gravity", "Inception", "Memento",
          "Se7en", "Zodiac", "Sicario", "Prisoners", "Drive", "Collateral", "Thief"]
QUALITIES = ["", " 720p", " 1080p", " 2160p", " [1080p] [BluRay] [YTS.MX]"]


def sparse(path: str, size: int) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)


def make_library(root: str, folders: int = 300, seed: int = 7) -> None:
    """A library of about `folders` movie folders made of sparse files (takes no space)."""
    rnd = random.Random(seed)
    for i in range(folders):
        title = "{} {}".format(rnd.choice(TITLES), i // len(TITLES) or "")
        title = title.strip()
        year = 1960 + (i * 7) % 60
        folder = "{} ({}){}".format(title, year, rnd.choice(QUALITIES))
        base = os.path.join(root, folder)
        stem = "{} ({})".format(title, year)
        sparse(os.path.join(base, stem + ".mkv"), 700_000_000 + i * 1013)
        r = rnd.random()
        if r < 0.15:
            sparse(os.path.join(base, stem + "-sample.mkv"), 30_000_000 + i)
        if r < 0.30:
            sparse(os.path.join(base, "www.YTS.MX.jpg"), 50_000 + i)
        if 0.30 <= r < 0.45:
            sparse(os.path.join(base, "Subs", "English.srt"), 40_000 + i)
        if 0.45 <= r < 0.55:
            sparse(os.path.join(base, stem + ".en.srt"), 41_000 + i)
        if 0.55 <= r < 0.60:                       # a second copy elsewhere: a duplicate
            sparse(os.path.join(root, "{} ({}) 480p".format(title, year), stem + ".avi"),
                   300_000_000 + i)
        if 0.60 <= r < 0.63:                       # a folder with nothing useful left
            sparse(os.path.join(root, "leftover {}".format(i), "RARBG.txt"), 30)


def plan_for(lib: str, workers: int) -> dict:
    settings = Settings()
    settings.workers = workers
    scan = scan_mod.scan_library(RealFS(lib), settings)
    holding = os.path.join(os.path.dirname(lib), settings.holding_dirname)
    plan = cli.build_plan(scan, settings, holding, "2026-12-03T12:00:00")
    return json.loads(report_mod.render_json(plan))


def canonical(value) -> str:
    return json.dumps(value, sort_keys=False, ensure_ascii=False, separators=(",", ":"))


class SameResultWithThreads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="plexfixer-scanjobs-")
        cls.lib = os.path.join(cls.tmp, "media", "Movies")
        make_library(cls.lib, 300)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_one_and_eight_readers_make_the_same_plan(self):
        one = plan_for(self.lib, 1)
        eight = plan_for(self.lib, 8)
        self.assertGreater(len(one["scan"]["units"]), 250)
        self.assertTrue(one["operations"])
        for key in ("scan", "operations", "layout", "groups"):
            with self.subTest(part=key):
                self.assertEqual(canonical(one[key]), canonical(eight[key]))

    def test_plan_json_is_compact_and_round_trips(self):
        settings = Settings()
        scan = scan_mod.scan_library(RealFS(self.lib), settings)
        plan = cli.build_plan(scan, settings, os.path.join(self.tmp, "hold"),
                              "2026-12-03T12:00:00")
        text = report_mod.render_json(plan)
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\n", text[:-1])                # one line, no indent
        self.assertNotIn('", "', text[:2000])
        self.assertEqual(json.loads(text), json.loads(json.dumps(to_jsonable(plan))))

    def test_reading_is_not_slower_with_threads(self):
        fs = RealFS(self.lib)
        times = {}
        for workers in (1, 8):
            settings = Settings()
            settings.workers = workers
            started = time.perf_counter()
            for _ in range(3):
                scan_mod._read_tree(fs, settings, None)
            times[workers] = (time.perf_counter() - started) / 3
        # generous: threads may not help on a fast disk, but must not cost much
        self.assertLess(times[8], times[1] * 4 + 0.5, times)


class WaitingIsLinear(unittest.TestCase):
    def test_ten_thousand_tiny_jobs_finish_quickly_in_order(self):
        n = 10_000
        jobs = [(str(i), (lambda i=i: i * 2)) for i in range(n)]
        seen = []
        started = time.perf_counter()
        results = scan_mod._run_jobs(jobs, 8, seen.append)
        took = time.perf_counter() - started
        self.assertEqual(results, [i * 2 for i in range(n)])
        self.assertEqual(len(seen), n)
        self.assertIn("Reading folder 10,000 of 10,000", seen[-1])
        # the old wait(FIRST_COMPLETED) loop took about 7 s here; now well under 1 s
        self.assertLess(took, 4.0)

    def test_an_error_in_a_job_is_raised_again(self):
        def boom():
            raise ValueError("bad folder")
        jobs = [("a", lambda: 1), ("b", boom), ("c", lambda: 3)]
        with self.assertRaises(ValueError):
            scan_mod._run_jobs(jobs, 4, None)

    def test_iter_finished_gives_each_future_once(self):
        gate = threading.Event()
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(lambda i=i: (gate.wait(5), i)[1]) for i in range(50)]
            futures.append(pool.submit(lambda: -1))
            gate.set()
            got = list(iter_finished(futures, step_s=0.01))
        self.assertEqual(len(got), len(futures))
        self.assertEqual(set(got), set(futures))

    def test_iter_finished_keeps_waiting_in_short_steps(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(time.sleep, 0.2)
            got = list(iter_finished([fut], step_s=0.01))
        self.assertEqual(got, [fut])

    def test_iter_finished_with_nothing(self):
        self.assertEqual(list(iter_finished([])), [])


class ProbeAndHealthOrder(unittest.TestCase):
    def test_probe_many_returns_every_file_in_job_order(self):
        rnd = random.Random(3)

        def fake_probe(path, ffprobe, timeout_s=60, file_size=None):
            time.sleep(rnd.random() / 500)
            return ProbeInfo(ok=True, width=int(path.rsplit("-", 1)[1]))
        jobs = [("/x/m-{}".format(i), i, 1.0) for i in range(300)]
        done = []
        with mock.patch.object(probe_mod, "probe_file", side_effect=fake_probe):
            out = probe_mod.probe_many(jobs, "ffprobe", workers=8,
                                       progress=lambda d, t: done.append((d, t)))
        self.assertEqual(list(out), [j[0] for j in jobs])
        self.assertEqual([info.width for info in out.values()], list(range(300)))
        self.assertEqual(done[-1], (300, 300))
        self.assertEqual([d for d, _ in done], list(range(1, 301)))

    def test_check_many_returns_results_in_job_order(self):
        rnd = random.Random(5)

        def fake_check(abs_path, relpath, *a, **k):
            time.sleep(rnd.random() / 500)
            return health_mod.VideoHealth(relpath=relpath)
        jobs = [health_mod.Job(relpath="m{}.mkv".format(i), abs_path="/x/m{}.mkv".format(i))
                for i in range(200)]
        counts = []
        with mock.patch.object(health_mod, "check_video", side_effect=fake_check):
            out = health_mod.check_many(jobs, "ffmpeg", workers=4,
                                        on_result=lambda d, t, r: counts.append(d))
        self.assertEqual([r.relpath for r in out], [j.relpath for j in jobs])
        self.assertEqual(counts, list(range(1, 201)))


if __name__ == "__main__":
    unittest.main()
