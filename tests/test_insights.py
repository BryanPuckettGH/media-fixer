"""Tests for plexfixer.insights (library insights for the Mac app's Overview)."""
import copy
import io
import json
import os
import random
import tempfile
import unittest

from plexfixer import insights

HERE = os.path.dirname(os.path.abspath(__file__))
REAL_PLAN = os.path.join(os.path.dirname(HERE), "reports", "2026-11-09_13-22-51", "plan.json")

GB = 1000 ** 3


def probe(tier, codec="h264", hdr=None, channels=2, mbps=2.0, duration=7200.0,
          width=None, height=None, ok=True):
    widths = {2160: 3840, 1080: 1920, 720: 1280, 480: 720, 240: 368}
    heights = {2160: 2160, 1080: 1080, 720: 720, 480: 480, 240: 272}
    return {"ok": ok, "error": None if ok else "Invalid data", "width": width or widths.get(tier, 0),
            "height": height or heights.get(tier, 0), "duration_s": duration,
            "video_codec": codec, "bit_rate": int(mbps * 1e6) if mbps else None,
            "bit_depth": 8, "hdr": hdr, "audio_codec": "aac", "audio_channels": channels,
            "container": "matroska", "tier": tier,
            "tier_label": {2160: "4K", 1080: "1080p", 720: "720p"}.get(tier, "unknown")}


def unit(uid, size=None, pr=None, art=("poster", "fanart"), parsed_quality=None, nfo=None):
    folder, name = uid.rsplit("/", 1)
    if size is None:
        size = int(((pr or {}).get("bit_rate") or 2e6) * ((pr or {}).get("duration_s") or 7200) / 8)
    return {
        "id": uid, "folder_relpath": folder, "container_relpath": None,
        "videos": [{"relpath": uid, "name": name, "size": size, "mtime": 0, "kind": "video"}],
        "artwork": [{"relpath": folder + "/" + a + ".jpg", "name": a + ".jpg", "size": 1000,
                     "kind": "artwork", "art_type": a} for a in art],
        "parsed_folder": {"raw": folder, "title": folder, "norm_title": folder.lower(),
                          "quality": parsed_quality},
        "parsed_file": None, "nfo": nfo, "probe": pr,
    }


def ident(key, title, year, collection=None, edition=None):
    return {"key": key, "title": title, "year": year, "edition": edition,
            "collection": collection, "source": "nfo", "confidence": "high"}


def make_plan():
    """A small library: every quality, a duplicate group, a possible group, a hog."""
    units, ids = [], {}

    def add(uid, title, year, pr, key=None, collection=None, **kw):
        units.append(unit(uid, pr=pr, **kw))
        ids[uid] = ident(key or "name:" + title.lower() + "|" + str(year), title, year, collection)

    add("Dune (2021)/Dune (2021).mkv", "Dune", 2021, probe(2160, "hevc", "DV", 8, mbps=20))
    add("Tenet (2020)/Tenet (2020).mkv", "Tenet", 2020, probe(2160, "hevc", None, 6, mbps=15))
    add("Heat (1995)/Heat (1995).mkv", "Heat", 1995, probe(1080, "h264", "HDR10", 6))
    for i in range(6):
        add("Film {0} (2010)/Film {0} (2010).mp4".format(i), "Film {}".format(i), 2010,
            probe(1080, "h264", None, 2), collection="Films" if i < 3 else None)
    # A 1080p space hog: 10 Mb/s for 2 hours, typical is 2 Mb/s -> 7.2 GB extra.
    add("Hog (2015)/Hog (2015).mkv", "Hog", 2015, probe(1080, "h264", None, 6, mbps=10))
    add("Old (1960)/Old (1960).avi", "Old", 1960, probe(240, "mpeg4", None, 1, mbps=0.8))
    add("Newish (2019)/Newish (2019).mp4", "Newish", 2019, probe(720, "vp9", None, 3, mbps=1))
    add("Older (2001)/Older (2001).mp4", "Older", 2001, probe(720, "h264", None, None, mbps=1))
    # Unreadable copy with no quality in the name.
    add("Broken (2005)/Broken (2005).mkv", "Broken", 2005, probe(0, None, ok=False, mbps=None,
                                                                     channels=None))
    # A duplicate group: a 720p copy (removed) next to a 1080p copy (kept).
    add("Up (2009)/Up (2009) 1080p.mkv", "Up", 2009, probe(1080, "h264", None, 6),
        key="imdb:tt1049413")
    add("Up (2009) 720p/Up (2009).mp4", "Up", 2009, probe(720, "h264", None, 2, mbps=1),
        key="imdb:tt1049413")
    # Same identity, other edition, kept apart: the 720p one is no upgrade candidate.
    add("Blade (1998) {edition-Uncut}/Blade (1998).mp4", "Blade", 1998,
        probe(720, "h264", None, 2, mbps=1), key="imdb:tt0120611")
    add("Blade (1998)/Blade (1998).mkv", "Blade", 1998, probe(1080, "h264", None, 2),
        key="imdb:tt0120611")
    groups = [
        {"group_id": "imdb:tt1049413|", "title": "Up", "year": 2009, "edition": None,
         "identity_key": "imdb:tt1049413", "keeper_id": "Up (2009)/Up (2009) 1080p.mkv",
         "status": "review", "kind": "duplicate", "flags": [], "reclaim_bytes": 900000000,
         "members": [{"unit_id": "Up (2009)/Up (2009) 1080p.mkv", "action": "keep", "reason": ""},
                     {"unit_id": "Up (2009) 720p/Up (2009).mp4", "action": "remove",
                      "reason": ""}]},
        {"group_id": "name:x|possible", "title": "Film 4", "year": 2010, "edition": None,
         "identity_key": "name:film 4|2010", "keeper_id": None, "status": "review",
         "kind": "possible", "flags": [], "reclaim_bytes": 0,
         "members": [{"unit_id": "Film 4 (2010)/Film 4 (2010).mp4", "action": "review",
                      "reason": ""},
                     {"unit_id": "Film 5 (2010)/Film 5 (2010).mp4", "action": "review",
                      "reason": ""}]},
    ]
    layout = [{"unit_id": u["id"], "missing_art": ["clearlogo"] if i % 2 else []}
              for i, u in enumerate(units)]
    layout[0]["missing_art"] = ["poster", "fanart"]
    return {
        "root": "/Volumes/Test/Movies", "created_at": "2026-11-26T10:00:00-05:00",
        "settings": {"collection_min_movies": 2},
        "scan": {"root": "/Volumes/Test/Movies", "units": units, "total_files": 99,
                 "total_bytes": 10 ** 12},
        "identities": ids, "groups": groups,
        "quality_flags": [{"unit_id": "Old (1960)/Old (1960).avi", "problem": "very_low_resolution",
                           "detail": "", "suggested_action": "replace"},
                          {"unit_id": "Broken (2005)/Broken (2005).mkv", "problem": "unreadable",
                           "detail": "", "suggested_action": "review"}],
        "layout": layout,
        "collections": {"Films": ["Film 0 (2010)/Film 0 (2010).mp4",
                                  "Film 1 (2010)/Film 1 (2010).mp4",
                                  "Film 2 (2010)/Film 2 (2010).mp4"],
                        "Up and more": ["Up (2009)/Up (2009) 1080p.mkv"]},
        "summary": {"movies": 0},
        "version": 1,
    }


def by_key(rows):
    return {r["key"]: r for r in rows}


class ComputeTests(unittest.TestCase):
    def setUp(self):
        self.plan = make_plan()
        self.ins = insights.compute_insights(self.plan)
        self.totals = self.ins["totals"]

    def test_totals_and_movies_follow_groups(self):
        t = self.totals
        self.assertEqual(t["copies"], 18)
        self.assertEqual(t["video_files"], 18)
        # Two groups (one duplicate, one possible) each count as one movie.
        self.assertEqual(t["movies"], 16)
        self.assertEqual(t["files"], 99)
        self.assertEqual(t["bytes"], 10 ** 12)
        units = self.plan["scan"]["units"]
        self.assertEqual(t["video_bytes"], sum(u["videos"][0]["size"] for u in units))
        self.assertEqual(t["checked_copies"], 17)
        self.assertEqual(t["unchecked_copies"], 1)
        self.assertEqual(t["hdr_copies"], 2)
        self.assertGreater(t["runtime_hours"], 0)

    def test_every_chart_adds_up(self):
        t, ins = self.totals, self.ins
        for section in ("quality", "codecs", "audio"):
            self.assertEqual(sum(r["count"] for r in ins[section]), t["copies"], section)
            self.assertEqual(sum(r["bytes"] for r in ins[section]), t["video_bytes"], section)
        self.assertEqual(sum(r["count"] for r in ins["decades"]), t["movies"])
        self.assertEqual(sum(r["count"] for r in ins["hdr"]), t["hdr_copies"])

    def test_quality_buckets(self):
        q = by_key(self.ins["quality"])
        self.assertEqual([r["label"] for r in self.ins["quality"]],
                         ["4K HDR", "4K", "1080p", "720p", "SD", "Unknown"])
        self.assertEqual(q["4k_hdr"]["count"], 1)
        self.assertEqual(q["4k"]["count"], 1)
        self.assertEqual(q["1080p"]["count"], 10)      # 1080p HDR counts as 1080p
        self.assertEqual(q["720p"]["count"], 4)
        self.assertEqual(q["sd"]["count"], 1)
        self.assertEqual(q["unknown"]["count"], 1)

    def test_codecs_hdr_audio(self):
        c = by_key(self.ins["codecs"])
        self.assertEqual([r["key"] for r in self.ins["codecs"]],
                         ["hevc", "h264", "av1", "mpeg4", "other", "unknown"])
        self.assertEqual(c["hevc"]["count"], 2)
        self.assertEqual(c["mpeg4"]["count"], 1)
        self.assertEqual(c["other"]["count"], 1)
        self.assertEqual(c["other"]["codecs"], ["vp9"])
        self.assertEqual(c["unknown"]["count"], 1)
        self.assertEqual(c["av1"]["count"], 0)          # zero buckets stay in the list
        h = by_key(self.ins["hdr"])
        self.assertEqual(h["dolby_vision"]["count"], 1)
        self.assertEqual(h["hdr10"]["count"], 1)
        self.assertEqual(h["hlg"]["count"], 0)
        a = by_key(self.ins["audio"])
        self.assertEqual(a["7.1"]["count"], 1)
        self.assertEqual(a["1.0"]["count"], 1)
        self.assertEqual(a["other"]["count"], 1)        # 3 channels
        self.assertEqual(a["unknown"]["count"], 2)      # unreadable + no audio channels

    def test_decades_are_contiguous(self):
        labels = [r["label"] for r in self.ins["decades"]]
        self.assertEqual(labels[0], "1960s")
        self.assertIn("1970s", labels)                  # gap decade filled with zero
        self.assertEqual(by_key(self.ins["decades"])["1970s"]["count"], 0)
        self.assertEqual(labels[-1], "Unknown year")

    def test_biggest(self):
        biggest = self.ins["biggest"]
        self.assertEqual(len(biggest), 15)
        self.assertEqual(biggest[0]["title"], "Dune")
        sizes = [r["size_bytes"] for r in biggest]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_upgrade_candidates(self):
        rows = self.ins["upgrade_candidates"]
        titles = [r["title"] for r in rows]
        self.assertEqual(titles, ["Newish", "Older", "Old"])     # newest first
        self.assertNotIn("Up", titles)        # has a 1080p copy in its group
        self.assertNotIn("Blade", titles)     # another edition of it is 1080p
        self.assertEqual(rows[-1]["quality"], "SD")
        self.assertIn("368x272", rows[-1]["reason"])
        self.assertEqual(self.totals["upgrade_candidates"], 3)
        self.assertEqual(self.totals["upgrade_candidates_sd"], 1)

    def test_space_hogs(self):
        hogs = self.ins["space_hogs"]
        self.assertEqual([r["title"] for r in hogs], ["Hog"])
        self.assertEqual(hogs[0]["typical_mbps"], 2.0)
        self.assertEqual(hogs[0]["ratio"], 5.0)
        self.assertEqual(hogs[0]["extra_bytes"], int((10e6 - 2e6) * 7200 / 8))
        rates = by_key(self.ins["bitrate_by_quality"])
        self.assertEqual(rates["1080p"]["source"], "library")
        self.assertEqual(rates["1080p"]["threshold_mbps"], 4.0)
        self.assertEqual(rates["4k"]["source"], "reference")   # too few 4K copies

    def test_collections_missing_art_duplicates_problems(self):
        cols = self.ins["collections"]
        self.assertEqual(cols[0]["name"], "Films")
        self.assertEqual(cols[0]["count"], 3)
        self.assertEqual(self.totals["collections"], 2)
        art = by_key(self.ins["missing_art"])
        self.assertEqual(art["poster"]["count"], 1)
        self.assertEqual(art["clearlogo"]["count"], 9)
        self.assertEqual(self.totals["missing_art_movies"], 10)
        dup = self.ins["duplicates"]
        self.assertEqual(dup["groups"], 1)                # the possible group is not counted
        self.assertEqual(dup["possible_groups"], 1)
        self.assertEqual(dup["bytes"], 900000000)
        self.assertEqual(dup["review_bytes"], 900000000)
        self.assertEqual(dup["copies_to_remove"], 1)
        p = by_key(self.ins["problems"])
        self.assertEqual(p["unreadable"]["count"], 1)
        self.assertEqual(p["very_low_resolution"]["count"], 1)

    def test_highlights(self):
        text = "\n".join(self.ins["highlights"])
        self.assertTrue(self.ins["highlights"])
        self.assertLessEqual(len(self.ins["highlights"]), insights.HIGHLIGHTS_CAP)
        self.assertIn("16 movies (18 copies)", text)
        self.assertIn("% of your library is 1080p.", text)
        self.assertIn("You could free 900.0 MB", text.replace("900 MB", "900.0 MB"))
        self.assertIn("3 movies only have a copy below 1080p; 1 of them is SD.", text)

    def test_output_is_json_safe(self):
        text = insights.dumps(self.ins)
        self.assertEqual(json.loads(text)["kind"], "insights")
        self.assertNotIn("NaN", text)


class RobustnessTests(unittest.TestCase):
    def test_deterministic_when_order_changes(self):
        plan = make_plan()
        first = insights.dumps(insights.compute_insights(plan))
        shuffled = copy.deepcopy(plan)
        rng = random.Random(7)
        rng.shuffle(shuffled["scan"]["units"])
        rng.shuffle(shuffled["groups"])
        rng.shuffle(shuffled["layout"])
        shuffled["collections"] = dict(reversed(list(shuffled["collections"].items())))
        self.assertEqual(insights.dumps(insights.compute_insights(shuffled)), first)

    def test_no_probe_scan_uses_names(self):
        plan = make_plan()
        for u in plan["scan"]["units"]:
            u["probe"] = None
        plan["scan"]["units"][0]["videos"][0]["name"] = "Dune (2021) [4K HDR].mkv"
        plan["scan"]["units"][1]["parsed_folder"]["quality"] = "720p"
        ins = insights.compute_insights(plan)
        q = by_key(ins["quality"])
        self.assertEqual(q["4k_hdr"]["count"], 1)
        self.assertEqual(q["720p"]["count"], 1)
        self.assertEqual(q["unknown"]["count"], 16)
        self.assertEqual(by_key(ins["codecs"])["unknown"]["count"], 18)
        self.assertEqual(ins["space_hogs"], [])
        self.assertFalse(ins["probed"])
        self.assertIn("weren't checked", ins["highlights"][0])
        self.assertIn("from the file name", ins["upgrade_candidates"][0]["reason"])

    def test_old_minimal_plan(self):
        plan = {"scan": {"units": [
            unit("A (1999)/A (1999).avi", size=700 * 10 ** 6, pr=None, art=("poster",),
                 nfo={"runtime_min": 90, "year": 1999, "title": "A"}),
            {"id": "B/B.mkv", "videos": [{"name": "B.mkv", "size": -1}], "probe": {"ok": True}},
            {"id": "C/C.mkv"},
            "not a unit",
        ]}}
        ins = insights.compute_insights(plan)
        t = ins["totals"]
        self.assertEqual(t["copies"], 3)
        self.assertEqual(t["movies"], 3)
        self.assertEqual(t["runtime_hours"], 1.5)          # from the NFO
        self.assertEqual(ins["collections"], [])
        self.assertEqual(ins["duplicates"]["bytes"], 0)
        self.assertEqual(ins["duplicates"]["source"], "none")
        self.assertNotIn("No duplicate copies were found.", ins["highlights"])
        # No layout: missing art comes from the artwork found.
        self.assertEqual(by_key(ins["missing_art"])["poster"]["count"], 2)
        self.assertEqual(by_key(ins["missing_art"])["fanart"]["count"], 3)
        self.assertEqual(by_key(ins["decades"])["1990s"]["count"], 1)
        insights.dumps(ins)

    def test_empty_plan(self):
        ins = insights.compute_insights({"scan": {}})
        self.assertEqual(ins["totals"]["movies"], 0)
        self.assertEqual(ins["highlights"], ["No movies were found in this scan."])
        self.assertEqual(len(ins["quality"]), 6)
        self.assertEqual([r["key"] for r in ins["decades"]], ["unknown"])

    def test_bad_numbers_are_ignored(self):
        plan = make_plan()
        u = plan["scan"]["units"][0]
        u["probe"]["duration_s"] = float("nan")
        u["probe"]["bit_rate"] = "lots"
        u["videos"][0]["size"] = None
        text = insights.dumps(insights.compute_insights(plan))
        self.assertNotIn("NaN", text)

    def test_format_bytes(self):
        self.assertEqual(insights.format_bytes(0), "0 MB")
        self.assertEqual(insights.format_bytes(850 * 10 ** 6), "850 MB")
        self.assertEqual(insights.format_bytes(48 * GB), "48.0 GB")
        self.assertEqual(insights.format_bytes(4_200_000_000_000), "4.2 TB")
        self.assertEqual(insights.format_bytes(-5), "unknown size")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.report = os.path.join(self.tmp.name, "2026-11-26_10-00-00")
        os.makedirs(self.report)
        with open(os.path.join(self.report, "plan.json"), "w", encoding="utf-8") as handle:
            json.dump(make_plan(), handle)

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        code = insights.main(args, stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def events(self, stdout):
        lines = [line for line in stdout.splitlines() if line.strip()]
        return [json.loads(line) for line in lines]   # every line must be JSON

    def test_json_progress_done_event(self):
        target = os.path.join(self.tmp.name, "out", "insights.json")
        code, out, err = self.run_main([self.report, "--out", target, "--json-progress"])
        self.assertEqual(code, 0, err)
        events = self.events(out)
        done = events[-1]
        self.assertEqual(done["event"], "done")
        self.assertEqual(done["command"], "insights")
        self.assertEqual(done["exit"], 0)
        self.assertEqual(done["result"], target)
        self.assertEqual(done["report_dir"], self.report)
        self.assertTrue(done["highlights"])
        self.assertIn("phase", {e["event"] for e in events})
        self.assertIn("progress", {e["event"] for e in events})
        self.assertIn("Insights saved", err)
        with open(target, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["kind"], "insights")
        self.assertEqual([n for n in os.listdir(os.path.dirname(target)) if n.endswith(".tmp")], [])

    def test_default_output_next_to_plan(self):
        code, out, err = self.run_main([self.report])
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(self.report, "insights.json")))
        self.assertIn("Insights saved", out)

    def test_plan_file_and_out_directory(self):
        plan_path = os.path.join(self.report, "plan.json")
        code, _, err = self.run_main([plan_path, "--out", self.tmp.name])
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "insights.json")))

    def assert_error(self, args, needle):
        code, out, err = self.run_main(args + ["--json-progress"])
        self.assertEqual(code, 2)
        events = self.events(out)
        final = [e for e in events if e["event"] in ("done", "error")]
        self.assertEqual(len(final), 1, events)        # exactly one done/error event, last
        self.assertIs(final[0], events[-1])
        self.assertEqual(final[0]["event"], "error")
        self.assertEqual(final[0]["command"], "insights")
        self.assertEqual(final[0]["exit"], 2)
        self.assertIn(needle, final[0]["message"])
        self.assertIn(needle, err)

    def test_errors(self):
        self.assert_error([os.path.join(self.tmp.name, "nope")], "Can't find")
        empty = os.path.join(self.tmp.name, "empty")
        os.makedirs(empty)
        self.assert_error([empty], "no plan.json")
        with open(os.path.join(empty, "tv-plan.json"), "w") as handle:
            handle.write("{}")
        self.assert_error([empty], "TV report")
        with open(os.path.join(self.report, "plan.json"), "w") as handle:
            handle.write('{"scan": ')
        self.assert_error([self.report], "damaged")
        self.assert_error([self.report, "--bogus"], "Command line problem")
        self.assert_error([], "Command line problem")


@unittest.skipUnless(os.path.isfile(REAL_PLAN), "the real plan.json is not here")
class RealPlanTests(unittest.TestCase):
    """Reads the real plan in place (read only); writes nothing."""

    def test_real_plan(self):
        plan = insights.load_plan(REAL_PLAN)
        ins = insights.compute_insights(plan)
        t = ins["totals"]
        self.assertEqual(t["movies"], plan["summary"]["movies"])
        self.assertEqual(t["copies"], len(plan["scan"]["units"]))
        self.assertEqual(sum(r["count"] for r in ins["quality"]), t["copies"])
        self.assertEqual(t["duplicate_bytes"], plan["summary"]["duplicate_bytes"])
        self.assertEqual(t["missing_art_movies"], plan["summary"]["missing_art_movies"])
        self.assertEqual(len(ins["biggest"]), 15)
        self.assertLessEqual(len(ins["collections"]), 30)
        self.assertTrue(ins["highlights"])
        insights.dumps(ins)


if __name__ == "__main__":
    unittest.main()
