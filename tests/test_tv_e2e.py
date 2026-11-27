"""End-to-end test of python3 -m plexfixer.tv on a temp folder of small fake files (--no-probe).

scan -> apply (preview, then --yes) -> a new scan proposes nothing -> undo -> the
listing is exactly the original; undo again changes nothing.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FILES = {
    "Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.mkv": b"a" * 40,
    "Breaking Bad/Season 1/Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.eng.srt": b"s",
    "Breaking Bad/Season 1/breaking.bad.s01e01.1080p.mkv": b"b" * 80,
    "Breaking Bad/Season 1/Breaking Bad - S01E02-E03 - Cat's in the Bag.mkv": b"c",
    "Breaking Bad/poster.jpg": b"p",
    "Breaking Bad/tvshow.nfo": b"n",
    "Breaking.Bad.S02.1080p.BluRay.x264-GRP/Breaking.Bad.S02E01.Seven.Thirty-Seven.mkv": b"d",
    "Breaking.Bad.S02.1080p.BluRay.x264-GRP/Sample/breaking.bad.s02e01.sample.mkv": b"e",
    "Breaking.Bad.S02.1080p.BluRay.x264-GRP/RARBG.txt": b"f",
    "Breaking.Bad.S02.1080p.BluRay.x264-GRP/.DS_Store": b"g",
    "Doctor Who (2005)/Specials/Doctor.Who.2005.S00E01.The.Christmas.Invasion.mkv": b"h",
    "The Colbert Report/Season 08/The.Colbert.Report.2011.11.15.Elijah.Wood.720p.mkv": b"i",
    "Grey's Anatomy (2005) - s01e01 - pt1.avi": b"j",
    "Grey's Anatomy (2005) - s01e01 - pt2.avi": b"k",
    "Show.1x02.avi": b"l",
    "random movie.mkv": b"m",
}


def listing(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        for d in dirnames:
            out.append(os.path.normpath(os.path.join(rel, d)) + "/")
        for f in filenames:
            path = os.path.join(dirpath, f)
            with open(path, "rb") as fh:
                out.append((os.path.normpath(os.path.join(rel, f)), fh.read()))
    return sorted(out, key=str)


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-tv-e2e-")
        self.lib = os.path.join(self.tmp, "TV Shows")
        for rel, data in FILES.items():
            path = os.path.join(self.lib, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
        self.env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1",
                        PLEXFIXER_HOME=os.path.join(self.tmp, "home"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tv(self, *args, code=0):
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.tv"] + list(args),
                              cwd=PROJECT, env=self.env, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(proc.returncode, code, proc.stderr)
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        return events

    def scan(self, name):
        out = os.path.join(self.tmp, name)
        events = self.run_tv("scan", self.lib, "--no-probe", "--out", out, "--json-progress")
        self.assertEqual(events[-1]["event"], "done")
        self.assertEqual(events[-1]["exit"], 0)
        with open(events[-1]["plan"], encoding="utf-8") as fh:
            return out, json.load(fh)

    def test_scan_apply_rescan_undo(self):
        original = listing(self.lib)
        report, plan = self.scan("report1")
        self.assertEqual(plan["kind"], "tv-plan")
        review = [o for o in plan["operations"] if o["status"] == "review"]
        self.assertTrue(review)        # no ffprobe: the duplicate waits for a look
        # preview changes nothing
        events = self.run_tv("apply", report, "--json-progress")
        done = events[-1]
        self.assertTrue(done["preview"])
        self.assertIsNone(done["run_dir"])
        self.assertTrue(done["preview_items"])
        self.assertEqual(listing(self.lib), original)
        # approve the duplicate so one copy really goes to the holding folder
        approve = os.path.join(self.tmp, "approve.json")
        with open(approve, "w", encoding="utf-8") as fh:
            json.dump(sorted({o["unit_id"] for o in review}), fh)
        events = self.run_tv("apply", report, "--yes", "--approve", approve, "--json-progress")
        done = events[-1]
        self.assertEqual((done["event"], done["exit"], done["preview"]), ("done", 0, False))
        self.assertTrue(os.path.isfile(done["journal"]))
        self.assertTrue(done["journal"].endswith("plex-fixer-tv-undo.jsonl"))
        self.assertTrue(os.path.isfile(os.path.join(report, "tv-apply-result.json")))
        run_dir = done["run_dir"]
        self.assertEqual(os.path.dirname(run_dir), os.path.join(self.tmp, "_Plex Fixer Holding"))
        self.assertTrue(run_dir.endswith(" tv"))
        self.assertTrue(os.path.isfile(os.path.join(
            run_dir, "Breaking Bad", "Season 1", "Breaking.Bad.S01E01.Pilot.720p.BluRay.x264-DEMAND.mkv")))
        self.assertTrue(os.path.isfile(os.path.join(
            self.lib, "Breaking Bad", "Season 01", "Breaking Bad - s01e01.mkv")))
        self.assertTrue(os.path.isfile(os.path.join(
            self.lib, "Doctor Who (2005)", "Season 00",
            "Doctor Who (2005) - s00e01 - The Christmas Invasion.mkv")))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Breaking.Bad.S02.1080p.BluRay.x264-GRP")))
        # a new scan proposes nothing
        _report2, plan2 = self.scan("report2")
        self.assertEqual(plan2["operations"], [])
        # undo puts everything back exactly
        events = self.run_tv("undo", run_dir, "--json-progress")
        self.assertTrue(events[-1]["preview"])
        events = self.run_tv("undo", run_dir, "--yes", "--json-progress")
        self.assertEqual((events[-1]["event"], events[-1]["exit"]), ("done", 0))
        self.assertEqual(listing(self.lib), original)
        events = self.run_tv("undo", run_dir, "--yes", "--json-progress")
        self.assertEqual(events[-1]["summary"]["restored"], 0)
        self.assertEqual(listing(self.lib), original)

    def test_exclude_and_changed_files(self):
        report, plan = self.scan("report1")
        moves = [o for o in plan["operations"] if o["op"] == "move"]
        excluded = moves[0]["unit_id"]
        exclude = os.path.join(self.tmp, "exclude.json")
        with open(exclude, "w", encoding="utf-8") as fh:
            json.dump([excluded], fh)
        changed = os.path.join(self.lib, "Show.1x02.avi")
        with open(changed, "ab") as fh:
            fh.write(b"more")
        events = self.run_tv("apply", report, "--yes", "--exclude", exclude, "--json-progress")
        self.assertEqual(events[-1]["exit"], 0)
        self.assertTrue(os.path.isfile(os.path.join(self.lib, *excluded.split("/"))))
        self.assertTrue(os.path.isfile(changed))
        with open(os.path.join(report, "tv-apply-result.json"), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertIn("Show.1x02.avi", [s["src"] for s in result["skipped"]])

    def test_errors_are_json(self):
        events = self.run_tv("scan", os.path.join(self.tmp, "missing"), "--no-probe", "--out",
                             os.path.join(self.tmp, "r"), "--json-progress", code=2)
        self.assertEqual((events[-1]["event"], events[-1]["exit"]), ("error", 2))
        events = self.run_tv("scan", self.lib, "--no-probe", "--out",
                             os.path.join(self.lib, "report"), "--json-progress", code=2)
        self.assertEqual(events[-1]["event"], "error")
        events = self.run_tv("apply", os.path.join(self.tmp, "nothing"), "--json-progress", code=2)
        self.assertEqual(events[-1]["event"], "error")
        events = self.run_tv("scan", self.lib, "--ffprobe", os.path.join(self.tmp, "no-ffprobe"),
                             "--out", os.path.join(self.tmp, "r2"), "--json-progress", code=3)
        self.assertEqual((events[-1]["event"], events[-1]["exit"]), ("error", 3))


class MessyEndToEnd(unittest.TestCase):
    """Folder letter-case fixes and an episode in its own release folder, on a real disk."""

    FILES = {
        "breaking bad/season 1/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS/"
        "Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS.mkv": b"v" * 30,
        "breaking bad/season 1/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS/Subs/"
        "2_English.srt": b"s",
        "breaking bad/season 1/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS/RARBG.txt": b"j",
        "breaking bad/season 1/folder.jpg": b"p",
        "breaking bad/Season 01/Breaking Bad - s01e01.mkv": b"w" * 20,
        "breaking bad/Season 3/.DS_Store": b"d",
    }

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-tv-e2e2-")
        self.lib = os.path.join(self.tmp, "TV")
        for rel, data in self.FILES.items():
            path = os.path.join(self.lib, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
        self.env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1",
                        PLEXFIXER_HOME=os.path.join(self.tmp, "home"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tv(self, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.tv"] + list(args),
                              cwd=PROJECT, env=self.env, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def test_round_trip(self):
        original = listing(self.lib)
        out = os.path.join(self.tmp, "r1")
        done = self.run_tv("scan", self.lib, "--no-probe", "--out", out, "--json-progress")[-1]
        with open(done["plan"], encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertEqual([o for o in plan["operations"] if o["status"] == "review"], [])
        done = self.run_tv("apply", out, "--yes", "--json-progress")[-1]
        self.assertEqual(done["summary"]["failed"], 0)
        self.assertEqual(sorted(os.listdir(self.lib)), ["Breaking Bad"])
        season = os.path.join(self.lib, "Breaking Bad", "Season 01")
        self.assertEqual(sorted(os.listdir(os.path.join(self.lib, "Breaking Bad"))), ["Season 01"])
        self.assertEqual(sorted(os.listdir(season)), [
            "Breaking Bad - s01e01.mkv", "Breaking Bad - s01e05 - Gray Matter.en.srt",
            "Breaking Bad - s01e05 - Gray Matter.mkv", "Season01.jpg"])
        out2 = os.path.join(self.tmp, "r2")
        done2 = self.run_tv("scan", self.lib, "--no-probe", "--out", out2, "--json-progress")[-1]
        with open(done2["plan"], encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["operations"], [])
        self.run_tv("undo", done["run_dir"], "--yes", "--json-progress")
        self.assertEqual(listing(self.lib), original)


if __name__ == "__main__":
    unittest.main()
