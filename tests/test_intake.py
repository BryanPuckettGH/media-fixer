"""Tests for plexfixer.intake: add new downloads to the movie library.

Every test builds a throw-away downloads folder and library in a temp folder
with fake movie files (sparse, so they take no disk space) and runs the real
scan -> apply -> undo with --no-probe (or a fake probe).
"""
from __future__ import annotations

import errno
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from plexfixer import intake
from plexfixer import organize
from plexfixer.models import ProbeInfo

MOVIE = 60 * 1024 * 1024          # bigger than Settings.tiny_video_bytes (50 MB)
OLD = time.time() - 3 * 24 * 3600  # finished downloading days ago

MATRIX = "The.Matrix.1999.1080p.BluRay.x264-GROUP"
ALIEN = "Alien.1979.2160p.UHD.BluRay.x265-GRP"
INCEPTION = "Inception.2010.720p.WEB-DL.mkv"
HEAT_NFO = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<movie>\n'
            b'  <title>Heat</title>\n  <year>1995</year>\n'
            b'  <uniqueid type="imdb" default="true">tt0113277</uniqueid>\n</movie>\n')


def make(path, size=MOVIE, data=None, mtime=OLD):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        if data is not None:
            fh.write(data)
        else:
            fh.truncate(size)       # sparse file: the size is real, the disk use is not
    os.utime(path, (mtime, mtime))


def listing(root):
    """Every file (size, mtime in ns) and folder under root."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        for d in dirnames:
            out[os.path.normpath(os.path.join(rel_dir, d)) + "/"] = None
        for f in filenames:
            st = os.lstat(os.path.join(dirpath, f))
            out[os.path.normpath(os.path.join(rel_dir, f))] = (st.st_size, st.st_mtime_ns)
    return out


class IntakeCase(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="plexfixer-intake-test-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.inbox = os.path.join(self.base, "Downloads")
        self.library = os.path.join(self.base, "Movies")
        self.out = os.path.join(self.base, "report")
        os.makedirs(self.inbox)
        os.makedirs(self.library)

    # -- building blocks -------------------------------------------------

    def down(self, rel, **kw):
        make(os.path.join(self.inbox, *rel.split("/")), **kw)

    def lib(self, rel, **kw):
        make(os.path.join(self.library, *rel.split("/")), **kw)

    def add_matrix(self):
        self.down(MATRIX + "/" + MATRIX + ".mkv")
        self.down(MATRIX + "/" + MATRIX + ".en.srt", data=b"1\n00:00:01,000 --> 00:00:02,000\nHi\n")
        self.down(MATRIX + "/folder.jpg", data=b"\xff\xd8 poster")
        self.down(MATRIX + "/RARBG.txt", data=b"Torrent downloaded from RARBG")
        self.down(MATRIX + "/Sample/sample-the.matrix.mkv", size=4 * 1024 * 1024)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = intake.main(list(argv), out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def scan(self, *extra):
        code, out, err = self.run_cli("scan", self.inbox, "--library", self.library, "--out",
                                      self.out, "--no-probe", *extra)
        self.assertEqual(code, 0, err)
        with open(os.path.join(self.out, intake.PLAN_NAME), encoding="utf-8") as fh:
            return json.load(fh)

    def apply(self, *extra):
        return self.run_cli("apply", self.out, "--yes", *extra)

    def items(self, plan):
        return {i["src"]: i for i in plan["items"]}

    def run_dirs(self):
        holding = os.path.join(self.base, "_Plex Fixer Holding")
        if not os.path.isdir(holding):
            return []
        return sorted(os.path.join(holding, d) for d in os.listdir(holding)
                      if d.endswith(" intake"))

    def write_list(self, name, values):
        path = os.path.join(self.base, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(values, fh)
        return path


class ScanNamesTest(IntakeCase):
    def test_scene_named_downloads_get_library_names(self):
        self.add_matrix()
        self.down(INCEPTION)
        plan = self.scan()
        items = self.items(plan)
        matrix = items[MATRIX]
        self.assertEqual(matrix["status"], "auto", matrix["reasons"])
        folder = organize.movie_folder_name("The Matrix", 1999, None, quality="1080p")
        self.assertEqual(folder, "The Matrix (1999) [1080p]")
        self.assertEqual(matrix["dst"], folder)
        self.assertEqual(matrix["dst_abs"], os.path.join(self.library, folder))
        self.assertEqual((matrix["title"], matrix["year"], matrix["quality"]),
                         ("The Matrix", 1999, "1080p"))
        dsts = sorted(f["dst"] for f in matrix["files"])
        self.assertEqual(dsts, [folder + "/" + folder + ".en.srt", folder + "/" + folder + ".mkv",
                                folder + "/poster.jpg"])
        behind = sorted(lb["src"] for lb in matrix["left_behind"])
        self.assertEqual(behind, [MATRIX + "/RARBG.txt", MATRIX + "/Sample/sample-the.matrix.mkv"])
        loose = items[INCEPTION]
        self.assertEqual(loose["status"], "auto", loose["reasons"])
        self.assertEqual([f["dst"] for f in loose["files"]],
                         ["Inception (2010) [720p]/Inception (2010) [720p].mkv"])
        self.assertEqual(plan["summary"]["auto"], 2)
        self.assertEqual(plan["kind"], "intake-plan")

    def test_names_follow_the_video_check_when_probed(self):
        self.add_matrix()

        def fake_probe_many(jobs, ffprobe, **kw):
            return {path: ProbeInfo(ok=True, width=3840, height=1600, duration_s=8160.0,
                                    video_codec="hevc", hdr="HDR10", tier=2160, tier_label="4K")
                    for path, _size, _mtime in jobs}

        with mock.patch.object(intake.probe_mod, "probe_many", side_effect=fake_probe_many):
            plan = intake.scan_intake(self.inbox, self.library, ffprobe="/fake/ffprobe")
        matrix = self.items(plan)[MATRIX]
        self.assertEqual(matrix["dst"], "The Matrix (1999) [4K HDR]")
        self.assertTrue(plan["probed"])

    def test_tv_episodes_and_names_without_a_year_need_a_look(self):
        self.down("Some.Show.2019.S01E02.1080p.WEB.h264-GRP.mkv")
        self.down("Holiday Video 1080p/Holiday Video 1080p.mkv")
        items = self.items(self.scan())
        tv = items["Some.Show.2019.S01E02.1080p.WEB.h264-GRP.mkv"]
        self.assertEqual(tv["status"], "review")
        self.assertTrue(any("TV episode" in r for r in tv["reasons"]), tv["reasons"])
        no_year = items["Holiday Video 1080p"]
        self.assertEqual(no_year["status"], "review")
        self.assertTrue(any("not sure which movie" in r for r in no_year["reasons"]))

    def test_recent_download_needs_a_look(self):
        self.down("Arrival.2016.1080p.BluRay/Arrival.2016.1080p.BluRay.mkv", mtime=time.time())
        item = self.items(self.scan())["Arrival.2016.1080p.BluRay"]
        self.assertEqual(item["status"], "review")
        self.assertIn("last few minutes", item["reason"])

    def test_tiny_video_needs_a_look(self):
        self.down("Arrival.2016.1080p.BluRay/Arrival.2016.1080p.BluRay.mkv", size=3 * 1024 * 1024)
        item = self.items(self.scan())["Arrival.2016.1080p.BluRay"]
        self.assertEqual(item["status"], "review")
        self.assertIn("very small", item["reason"])


class AlreadyInLibraryTest(IntakeCase):
    def test_same_title_and_year_is_reported_not_moved(self):
        self.lib("Alien (1979) [1080p]/Alien (1979) [1080p].mkv")
        self.down(ALIEN + "/" + ALIEN + ".mkv")
        self.down(INCEPTION)
        plan = self.scan()
        alien = self.items(plan)[ALIEN]
        self.assertEqual(alien["status"], "review")
        self.assertTrue(alien["can_move"])
        self.assertIn("Already in your library", alien["reason"])
        self.assertEqual(alien["quality"], "4K")
        self.assertEqual(len(alien["existing"]), 1)
        self.assertEqual(alien["existing"][0]["folder"], "Alien (1979) [1080p]")
        self.assertEqual(alien["existing"][0]["quality"], "1080p")
        self.assertIn("1080p", alien["reason"])
        self.assertIn("4K", alien["reason"])
        self.assertEqual(plan["summary"]["already_in_library"], 1)
        before_alien = {k: v for k, v in listing(self.inbox).items() if k.startswith("Alien")}
        before_lib = listing(self.library)
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        after_alien = {k: v for k, v in listing(self.inbox).items() if k.startswith("Alien")}
        self.assertEqual(after_alien, before_alien)
        after_lib = listing(self.library)
        self.assertEqual({k: v for k, v in after_lib.items() if k.startswith("Alien")}, before_lib)
        self.assertIn("Inception (2010) [720p]/", after_lib)

    def test_same_imdb_id_in_the_nfo_files(self):
        self.lib("Heat (1995) [720p]/Heat (1995) [720p].mkv")
        self.lib("Heat (1995) [720p]/Heat (1995) [720p].nfo", data=HEAT_NFO)
        self.down("McCauley.Job.1080p/McCauley.Job.1080p.mkv")
        self.down("McCauley.Job.1080p/McCauley.Job.1080p.nfo", data=HEAT_NFO)
        item = self.items(self.scan())["McCauley.Job.1080p"]
        self.assertEqual(item["status"], "review")
        self.assertEqual([e["folder"] for e in item["existing"]], ["Heat (1995) [720p]"])
        self.assertEqual(item["identity"]["imdb_id"], "tt0113277")

    def test_a_review_item_moves_only_when_included(self):
        self.lib("Alien (1979) [1080p]/Alien (1979) [1080p].mkv")
        self.down(ALIEN + "/" + ALIEN + ".mkv")
        self.scan()
        include = self.write_list("include.json", [ALIEN])
        code, out, err = self.apply("--include", include, "--json-progress")
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(
            self.library, "Alien (1979) [4K]", "Alien (1979) [4K].mkv")))
        self.assertTrue(os.path.isfile(os.path.join(
            self.library, "Alien (1979) [1080p]", "Alien (1979) [1080p].mkv")))
        done = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(done["event"], "done")
        self.assertEqual(done["summary"]["added"], 1)


class PartialDownloadsTest(IntakeCase):
    def test_partials_samples_and_junk_are_never_moved(self):
        self.down("Dune.2021.1080p.WEB/Dune.2021.1080p.WEB.mkv.part")
        self.down("Arrival.2016.1080p.BluRay/Arrival.2016.1080p.BluRay.mkv")
        self.down("Arrival.2016.1080p.BluRay/Arrival.2016.1080p.BluRay.en.srt.part", size=10)
        self.down("Tenet.2020.2160p.WEB.mkv")
        self.down("Tenet.2020.2160p.WEB.mkv.aria2", size=10)
        self.down("incomplete/Nope.2022.1080p.WEB.mkv")
        self.add_matrix()
        plan = self.scan()
        items = self.items(plan)
        self.assertNotIn("Dune.2021.1080p.WEB", items)
        for src in ("Arrival.2016.1080p.BluRay", "Tenet.2020.2160p.WEB.mkv"):
            self.assertFalse(items[src]["can_move"], src)
            self.assertIn("Still downloading", items[src]["reason"])
        left = {entry["path"] for entry in plan["left_in_inbox"]}
        self.assertIn("Dune.2021.1080p.WEB/Dune.2021.1080p.WEB.mkv.part", left)
        self.assertIn("incomplete", left)
        untouched = {k: v for k, v in listing(self.inbox).items() if not k.startswith(MATRIX)}
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        after = listing(self.inbox)
        self.assertEqual({k: v for k, v in after.items() if not k.startswith(MATRIX)}, untouched)
        # The Matrix moved, but its junk and its sample stayed in the downloads folder.
        self.assertEqual(sorted(k for k in after if k.startswith(MATRIX)),
                         [MATRIX + "/", MATRIX + "/RARBG.txt", MATRIX + "/Sample/",
                          MATRIX + "/Sample/sample-the.matrix.mkv"])

    def test_a_partial_that_appears_after_the_scan_stops_the_move(self):
        self.down("Up.2009.1080p.BluRay/Up.2009.1080p.BluRay.mkv")
        self.scan()
        self.down("Up.2009.1080p.BluRay/Up.2009.1080p.BluRay.en.srt.!qB", size=10)
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(
            self.inbox, "Up.2009.1080p.BluRay", "Up.2009.1080p.BluRay.mkv")))
        self.assertEqual(os.listdir(self.library), [])


class RoundTripTest(IntakeCase):
    def build(self):
        self.add_matrix()
        self.down(INCEPTION)
        self.down("Up.2009.1080p.BluRay/Up.2009.1080p.BluRay.mkv")
        self.down("Up.2009.1080p.BluRay/Subs/English.srt", data=b"1\n00:00:01,000 --> 00:00:02,000\n")
        self.lib("Alien (1979) [1080p]/Alien (1979) [1080p].mkv")
        self.down(ALIEN + "/" + ALIEN + ".mkv")

    def test_apply_then_undo_restores_both_listings_exactly(self):
        self.build()
        self.scan()
        inbox_before, library_before = listing(self.inbox), listing(self.library)
        code, out, err = self.apply("--json-progress")
        self.assertEqual(code, 0, err)
        events = [json.loads(line) for line in out.splitlines()]
        done = events[-1]
        self.assertEqual((done["event"], done["command"], done["preview"]), ("done", "apply", False))
        self.assertTrue(os.path.isfile(done["journal"]))
        self.assertTrue(done["journal"].endswith(intake.JOURNAL_NAME))
        run_dir = done["run_dir"]
        self.assertEqual(os.path.dirname(run_dir), os.path.join(self.base, "_Plex Fixer Holding"))
        self.assertRegex(os.path.basename(run_dir), r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d intake$")

        lib_now = listing(self.library)
        for path in ("The Matrix (1999) [1080p]/The Matrix (1999) [1080p].mkv",
                     "Inception (2010) [720p]/Inception (2010) [720p].mkv",
                     "Up (2009) [1080p]/Up (2009) [1080p].mkv",
                     "Up (2009) [1080p]/Up (2009) [1080p].en.srt"):
            self.assertIn(path, lib_now)
        self.assertNotIn("Alien (1979) [4K]/", lib_now)
        inbox_now = listing(self.inbox)
        self.assertNotIn("Up.2009.1080p.BluRay/", inbox_now)        # emptied, so removed
        self.assertNotIn(INCEPTION, inbox_now)
        self.assertIn(ALIEN + "/" + ALIEN + ".mkv", inbox_now)
        # Moves keep each file's size and date.
        self.assertEqual(lib_now["Inception (2010) [720p]/Inception (2010) [720p].mkv"],
                         inbox_before[INCEPTION])

        # Finder makes a .DS_Store in a new folder; undo must still put everything back.
        make(os.path.join(self.library, "Up (2009) [1080p]", ".DS_Store"), data=b"\0\0\0\1Bud1")
        code, out, err = self.run_cli("undo", run_dir, "--yes", "--json-progress")
        self.assertEqual(code, 0, err)
        done = json.loads(out.splitlines()[-1])
        self.assertEqual(done["summary"]["problems"], 0)
        self.assertEqual(done["summary"]["moved_back"], 6)   # Matrix 3, Inception 1, Up 2
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)
        parked = os.path.join(run_dir, intake.UNDO_SYSTEM_DIR, "Up (2009) [1080p]", ".DS_Store")
        self.assertTrue(os.path.isfile(parked))

        # Running undo again changes nothing.
        code, out, err = self.run_cli("undo", run_dir, "--yes", "--json-progress")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.splitlines()[-1])["summary"]["steps"], 0)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)

    def test_preview_changes_nothing(self):
        self.build()
        self.scan()
        inbox_before, library_before = listing(self.inbox), listing(self.library)
        code, out, err = self.run_cli("apply", self.out, "--json-progress")
        self.assertEqual(code, 0, err)
        done = json.loads(out.splitlines()[-1])
        self.assertTrue(done["preview"])
        self.assertEqual(sorted(os.path.basename(p["dst"]) for p in done["preview_items"]),
                         ["Inception (2010) [720p]", "The Matrix (1999) [1080p]",
                          "Up (2009) [1080p]"])
        for p in done["preview_items"]:
            self.assertEqual(set(p) >= {"src", "dst", "reason", "category", "size_bytes"}, True)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)
        self.assertEqual(self.run_dirs(), [])

    def test_undo_preview_changes_nothing(self):
        self.build()
        self.scan()
        self.apply()
        run_dir = self.run_dirs()[0]
        inbox_now, library_now = listing(self.inbox), listing(self.library)
        code, out, err = self.run_cli("undo", run_dir, "--json-progress")
        self.assertEqual(code, 0, err)
        done = json.loads(out.splitlines()[-1])
        self.assertTrue(done["preview"])
        self.assertEqual(len(done["preview_items"]), 6)
        self.assertEqual((listing(self.inbox), listing(self.library)), (inbox_now, library_now))

    def test_pack_folder_and_two_copies_of_one_movie(self):
        self.down("Pack/Heat.1995.1080p.BluRay.mkv")
        self.down("Pack/Ronin.1998.720p.BluRay.mkv")
        self.down("Up.2009.1080p.BluRay/Up.2009.1080p.BluRay.mkv")
        self.down("Up.2009.2160p.UHD/Up.2009.2160p.UHD.mkv")
        plan = self.scan()
        items = self.items(plan)
        self.assertEqual(len(items), 4)          # one src per movie, even in a shared folder
        self.assertEqual(items["Pack/Heat.1995.1080p.BluRay.mkv"]["status"], "auto")
        self.assertEqual(items["Pack/Ronin.1998.720p.BluRay.mkv"]["status"], "auto")
        for src in ("Up.2009.1080p.BluRay", "Up.2009.2160p.UHD"):
            self.assertEqual(items[src]["status"], "review")
            self.assertIn("2 downloads of this movie", items[src]["reason"])
        inbox_before = listing(self.inbox)
        include = self.write_list("include.json", ["Up.2009.1080p.BluRay", "Up.2009.2160p.UHD"])
        code, _out, err = self.apply("--include", include)
        self.assertEqual(code, 0, err)
        lib_now = listing(self.library)
        self.assertIn("Heat (1995) [1080p]/Heat (1995) [1080p].mkv", lib_now)
        self.assertIn("Ronin (1998) [720p]/Ronin (1998) [720p].mkv", lib_now)
        self.assertIn("Up (2009) [4K]/Up (2009) - 4K.mkv", lib_now)       # Plex versions
        self.assertIn("Up (2009) [4K]/Up (2009) - 1080p.mkv", lib_now)
        self.assertEqual(listing(self.inbox), {})                          # emptied folders removed
        code, _out, err = self.run_cli("undo", self.run_dirs()[0], "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), {})


class SafetyTest(IntakeCase):
    def test_scan_does_not_refuse_different_drives(self):
        self.down(INCEPTION)
        with mock.patch.object(intake, "_same_volume", return_value=False):
            code, out, err = self.run_cli("scan", self.inbox, "--library", self.library, "--out",
                                          self.out, "--no-probe", "--json-progress")
        self.assertEqual(code, 0, err)
        with open(os.path.join(self.out, intake.PLAN_NAME), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertTrue(plan["different_drives"])
        self.assertTrue(plan["summary"]["different_drives"])

    def test_nested_folders_are_refused(self):
        inside = os.path.join(self.library, "Downloads")
        os.makedirs(inside)
        code, _out, err = self.run_cli("scan", inside, "--library", self.library, "--out",
                                       self.out, "--no-probe")
        self.assertEqual(code, 2)
        self.assertIn("inside the movie library", err)
        code, _out, err = self.run_cli("scan", self.library, "--library", self.library, "--out",
                                       self.out, "--no-probe")
        self.assertEqual(code, 2)

    def test_changed_file_is_skipped(self):
        self.add_matrix()
        self.down(INCEPTION)
        self.scan()
        with open(os.path.join(self.inbox, MATRIX, MATRIX + ".mkv"), "ab") as fh:
            fh.write(b"more")
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, MATRIX, MATRIX + ".mkv")))
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, MATRIX, MATRIX + ".en.srt")))
        self.assertNotIn("The Matrix (1999) [1080p]", os.listdir(self.library))
        self.assertIn("Inception (2010) [720p]", os.listdir(self.library))
        with open(os.path.join(self.run_dirs()[0], intake.RESULT_NAME), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertEqual([s["src"] for s in result["skipped"]], [MATRIX])
        self.assertIn("changed after the scan", result["skipped"][0]["why"])

    def test_never_moves_into_an_existing_folder(self):
        self.down(INCEPTION)
        self.scan()
        os.makedirs(os.path.join(self.library, "Inception (2010) [720p]"))
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, INCEPTION)))
        self.assertEqual(os.listdir(os.path.join(self.library, "Inception (2010) [720p]")), [])

    def test_existing_folder_name_blocks_at_scan_time(self):
        self.lib("Inception (2010) [720p]/notes.txt", data=b"not a movie")
        self.down(INCEPTION)
        item = self.items(self.scan())[INCEPTION]
        self.assertFalse(item["can_move"])
        self.assertIn("already has a folder", item["reason"])

    def test_exclude_list_leaves_items_alone(self):
        self.add_matrix()
        self.down(INCEPTION)
        self.scan()
        exclude = self.write_list("exclude.json", [MATRIX])
        code, _out, err = self.apply("--exclude", exclude)
        self.assertEqual(code, 0, err)
        self.assertEqual(os.listdir(self.library), ["Inception (2010) [720p]"])
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, MATRIX, MATRIX + ".mkv")))

    def test_failed_move_puts_the_movie_back_whole(self):
        self.add_matrix()
        self.down(INCEPTION)
        self.scan()
        inbox_before = listing(self.inbox)
        real_rename = intake._rename_new

        def flaky(src, dst):
            if dst.endswith(".en.srt"):
                raise OSError(errno.EIO, "Input/output error")
            return real_rename(src, dst)

        with mock.patch.object(intake, "_rename_new", side_effect=flaky):
            code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertEqual(os.listdir(self.library), ["Inception (2010) [720p]"])
        after = listing(self.inbox)
        self.assertEqual({k: v for k, v in after.items() if k.startswith(MATRIX)},
                         {k: v for k, v in inbox_before.items() if k.startswith(MATRIX)})
        run_dir = self.run_dirs()[0]
        with open(os.path.join(run_dir, intake.RESULT_NAME), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertEqual([f["src"] for f in result["failed"]], [MATRIX])
        self.assertEqual(result["failed"][0]["problems"], [])
        # Undo then only has Inception left to put back.
        code, _out, err = self.run_cli("undo", run_dir, "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(os.listdir(self.library), [])

    def test_stops_after_twenty_failures_in_a_row(self):
        for n in range(25):
            self.down("Film.Number.{}.{}.1080p.WEB.mkv".format(n, 1950 + n))
        self.scan()
        with mock.patch.object(intake, "_rename_new",
                               side_effect=OSError(errno.EIO, "Input/output error")):
            code, _out, _err = self.apply()
        self.assertEqual(code, 1)
        with open(os.path.join(self.run_dirs()[0], intake.RESULT_NAME), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertTrue(result["stopped_early"])
        self.assertEqual(len(result["failed"]), intake.MAX_FAILS_IN_A_ROW)
        self.assertEqual(os.listdir(self.library), [])

    def test_missing_ffprobe_is_exit_3(self):
        self.down(INCEPTION)
        code, out, _err = self.run_cli("scan", self.inbox, "--library", self.library, "--out",
                                       self.out, "--ffprobe", os.path.join(self.base, "nope"),
                                       "--json-progress")
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out.splitlines()[-1])["exit"], 3)


class JsonProgressTest(IntakeCase):
    def test_scan_prints_only_json_lines(self):
        self.add_matrix()
        code, out, err = self.run_cli("scan", self.inbox, "--library", self.library, "--out",
                                      self.out, "--no-probe", "--json-progress")
        self.assertEqual(code, 0, err)
        events = [json.loads(line) for line in out.splitlines()]
        self.assertTrue(all(e["event"] in ("phase", "progress", "log", "done") for e in events))
        self.assertIn("scan", {e.get("phase") for e in events if e["event"] == "phase"})
        done = events[-1]
        self.assertEqual((done["event"], done["command"], done["exit"]), ("done", "scan", 0))
        self.assertEqual(done["plan"], os.path.join(self.out, intake.PLAN_NAME))
        self.assertEqual(done["summary"]["auto"], 1)
        self.assertIn("Ready to add", err)          # human text goes to stderr

    def test_usage_errors_come_as_json(self):
        code, out, _err = self.run_cli("scan", "--json-progress")
        self.assertEqual(code, 2)
        event = json.loads(out.splitlines()[-1])
        self.assertEqual((event["event"], event["command"], event["exit"]), ("error", "scan", 2))

    def test_apply_needs_a_plan(self):
        code, out, _err = self.run_cli("apply", self.base, "--json-progress")
        self.assertEqual(code, 2)
        self.assertIn("intake-plan.json", json.loads(out.splitlines()[-1])["message"])



class CrossDriveTest(IntakeCase):
    """The downloads folder is on another drive (st_dev differs; simulated)."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="plexfixer-intake-xdev-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.drive_a = os.path.join(self.base, "DriveA")       # downloads
        self.drive_b = os.path.join(self.base, "DriveB")       # movies
        self.inbox = os.path.join(self.drive_a, "Downloads")
        self.library = os.path.join(self.drive_b, "Movies")
        self.out = os.path.join(self.base, "report")
        os.makedirs(self.inbox)
        os.makedirs(self.library)
        real_a = os.path.realpath(self.drive_a)

        def fake_device(path):
            os.stat(path)                                    # still fails for a missing path
            real = os.path.realpath(path)
            return 7001 if (real == real_a or real.startswith(real_a + os.sep)) else 7002

        patcher = mock.patch.object(intake, "_device", side_effect=fake_device)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_dirs(self):
        holding = os.path.join(self.drive_b, "_Plex Fixer Holding")
        if not os.path.isdir(holding):
            return []
        return sorted(os.path.join(holding, d) for d in os.listdir(holding)
                      if d.endswith(" intake"))

    def journal(self, run_dir):
        with open(os.path.join(run_dir, intake.JOURNAL_NAME), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh.read().splitlines()]

    def test_copy_verify_hold_and_undo(self):
        self.add_matrix()
        self.down(INCEPTION)
        plan = self.scan()
        self.assertTrue(plan["different_drives"])
        inbox_before, library_before = listing(self.inbox), listing(self.library)
        code, out, err = self.apply("--json-progress")
        self.assertEqual(code, 0, err)
        done = json.loads(out.splitlines()[-1])
        self.assertEqual(done["summary"]["added"], 2)
        run_dir = done["run_dir"]
        self.assertEqual(os.path.dirname(run_dir), os.path.join(self.drive_b, "_Plex Fixer Holding"))

        lib_now = listing(self.library)
        movie = "Inception (2010) [720p]/Inception (2010) [720p].mkv"
        self.assertEqual(lib_now[movie], inbox_before[INCEPTION])      # same size and date
        self.assertIn("The Matrix (1999) [1080p]/The Matrix (1999) [1080p].en.srt", lib_now)
        self.assertFalse([k for k in lib_now if intake.TMP_SUFFIX in k])
        # The originals are not deleted: they wait in the downloads drive's holding folder.
        inbox_now = listing(self.inbox)
        self.assertNotIn(INCEPTION, inbox_now)
        self.assertIn(MATRIX + "/RARBG.txt", inbox_now)                 # junk stays
        held_root = os.path.join(self.drive_a, "_Plex Fixer Holding", os.path.basename(run_dir),
                                 intake.ORIGINALS_DIR)
        self.assertTrue(os.path.isfile(os.path.join(held_root, INCEPTION)))
        self.assertTrue(os.path.isfile(os.path.join(held_root, MATRIX, MATRIX + ".mkv")))

        lines = self.journal(run_dir)
        header = lines[0]
        self.assertEqual((header["type"], header["kind"], header["method"]),
                         ("header", "intake", "copy"))
        self.assertTrue(header["created_at"])
        self.assertEqual(header["library"], self.library)
        moves = [r for r in lines if r.get("type") == "intent" and r.get("action") == "move"]
        self.assertEqual(len(moves), 4)
        for rec in moves:
            self.assertTrue({"src", "dst", "size"} <= set(rec), rec)
            self.assertEqual(rec["method"], "copy")
            steps = [r["step"] for r in lines if r.get("type") == "step" and r["i"] == rec["i"]]
            self.assertEqual(steps, ["copied", "verified", "placed", "held"])
        shas = [r["sha256"] for r in lines if r.get("step") == "copied"]
        self.assertTrue(all(len(s) == 64 for s in shas))

        code, out, err = self.run_cli("undo", run_dir, "--yes", "--json-progress")
        self.assertEqual(code, 0, err)
        undone = json.loads(out.splitlines()[-1])
        self.assertEqual(undone["summary"]["problems"], 0)
        self.assertEqual(undone["summary"]["moved_back"], 4)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)
        # The library copies were put aside in the run folder, never deleted.
        parked = os.path.join(run_dir, intake.PARKED_DIR, *movie.split("/"))
        self.assertTrue(os.path.isfile(parked))
        code, out, _err = self.run_cli("undo", run_dir, "--yes", "--json-progress")
        self.assertEqual(json.loads(out.splitlines()[-1])["summary"]["steps"], 0)

    def test_a_bad_copy_is_put_aside_and_the_movie_stays(self):
        self.add_matrix()
        self.down(INCEPTION)
        self.scan()
        inbox_before, library_before = listing(self.inbox), listing(self.library)
        real_sha = intake._sha256_of

        def bad_sha(path, stop=None):
            bad = path.endswith(intake.TMP_SUFFIX) and ".mkv." in os.path.basename(path)
            return "0" * 64 if bad else real_sha(path, stop)

        with mock.patch.object(intake, "_sha256_of", side_effect=bad_sha):
            code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)
        run_dir = self.run_dirs()[0]
        with open(os.path.join(run_dir, intake.RESULT_NAME), encoding="utf-8") as fh:
            result = json.load(fh)
        self.assertEqual(sorted(f["src"] for f in result["failed"]), [INCEPTION, MATRIX])
        self.assertTrue(all(f["problems"] == [] for f in result["failed"]))
        # The unchecked copy is kept in the run folder, not deleted.
        parked = []
        for dirpath, _dirs, files in os.walk(os.path.join(run_dir, intake.PARKED_DIR)):
            parked.extend(files)
        self.assertTrue(parked)
        self.assertTrue(all(name.endswith(intake.TMP_SUFFIX) for name in parked))

    def test_a_file_already_at_the_temporary_name_is_left_alone(self):
        self.down(INCEPTION)
        self.scan()
        stray = os.path.join(self.library, "stray" + intake.TMP_SUFFIX)
        make(stray, data=b"not ours")
        inbox_before = listing(self.inbox)
        with mock.patch.object(intake, "_tmp_name", return_value="stray" + intake.TMP_SUFFIX):
            code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertEqual(listing(self.inbox), inbox_before)
        with open(stray, "rb") as fh:
            self.assertEqual(fh.read(), b"not ours")
        self.assertEqual(sorted(listing(self.library)), ["stray" + intake.TMP_SUFFIX])
        code, out, err = self.run_cli("undo", self.run_dirs()[0], "--yes", "--json-progress")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.splitlines()[-1])["summary"]["problems"], 0)
        self.assertTrue(os.path.isfile(stray))

    def test_stop_in_the_middle_of_a_copy(self):
        self.down(INCEPTION)
        self.scan()
        inbox_before, library_before = listing(self.inbox), listing(self.library)

        class StopSoon:
            def __init__(self):
                self.asked = 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            @property
            def requested(self):
                self.asked += 1
                return self.asked > 3

        with mock.patch.object(intake, "COPY_CHUNK", 1024 * 1024), \
                mock.patch.object(intake, "_StopFlag", StopSoon):
            code, _out, err = self.apply()
        self.assertEqual(code, intake.EXIT_INTERRUPTED, err)
        self.assertEqual(listing(self.inbox), inbox_before)
        self.assertEqual(listing(self.library), library_before)

    def test_same_drive_is_a_plain_rename(self):
        self.down(INCEPTION)
        with mock.patch.object(intake, "_device", return_value=1):
            self.scan()
            code, out, err = self.apply("--json-progress")
            self.assertEqual(code, 0, err)
        run_dir = json.loads(out.splitlines()[-1])["run_dir"]
        lines = self.journal(run_dir)
        self.assertEqual(lines[0]["method"], "move")
        moves = [r for r in lines if r.get("action") == "move"]
        self.assertEqual([m["method"] for m in moves], ["rename"])
        self.assertFalse([r for r in lines if r.get("type") == "step"])
        self.assertFalse(os.path.exists(os.path.join(self.drive_a, "_Plex Fixer Holding")))


class RunFolderTest(IntakeCase):
    def test_run_folders_are_claimed_never_shared(self):
        holding = os.path.join(self.base, "_Plex Fixer Holding")
        when = intake.datetime.datetime(2026, 1, 2, 3, 4, 5)
        first = intake.make_run_dir(holding, when)
        second = intake.make_run_dir(holding, when)
        self.assertEqual(os.path.basename(first), "2026-01-02_03-04-05 intake")
        self.assertEqual(os.path.basename(second), "2026-01-02_03-04-05 intake (2)")
        self.assertTrue(os.path.isdir(first) and os.path.isdir(second))

    def test_journal_shape_for_the_history(self):
        self.down(INCEPTION)
        self.scan()
        code, out, err = self.apply("--json-progress")
        self.assertEqual(code, 0, err)
        journal = json.loads(out.splitlines()[-1])["journal"]
        with open(journal, encoding="utf-8") as fh:
            lines = [json.loads(line) for line in fh.read().splitlines()]
        header = lines[0]
        self.assertEqual(header["type"], "header")
        for key in ("created_at", "library", "inbox", "kind", "version"):
            self.assertIn(key, header)
        moves = [r for r in lines if r.get("action") == "move"]
        self.assertEqual([(m["src"], m["dst"], m["size"]) for m in moves],
                         [(INCEPTION, "Inception (2010) [720p]/Inception (2010) [720p].mkv", MOVIE)])
        with self.assertRaises(FileExistsError):
            open(journal, "x", encoding="utf-8")


class VersionsTest(IntakeCase):
    def test_both_picks_are_shown_and_one_alone_gets_its_own_names(self):
        self.down("Up.2009.1080p.BluRay/Up.2009.1080p.BluRay.mkv")
        self.down("Up.2009.2160p.UHD/Up.2009.2160p.UHD.mkv")
        items = self.items(self.scan())
        hd = items["Up.2009.1080p.BluRay"]
        self.assertEqual(hd["dst"], "Up (2009) [1080p]")
        versions = hd["versions"]
        self.assertEqual(versions["dst"], "Up (2009) [4K]")
        self.assertEqual([f["dst"] for f in versions["files"]], ["Up (2009) [4K]/Up (2009) - 1080p.mkv"])
        self.assertEqual(sorted(c["src"] for c in versions["copies"]),
                         ["Up.2009.1080p.BluRay", "Up.2009.2160p.UHD"])
        self.assertEqual(versions["with"], ["Up.2009.2160p.UHD/Up.2009.2160p.UHD.mkv"])
        include = self.write_list("include.json", ["Up.2009.1080p.BluRay"])
        code, _out, err = self.apply("--include", include)
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(listing(self.library)),
                         ["Up (2009) [1080p]/", "Up (2009) [1080p]/Up (2009) [1080p].mkv"])
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, "Up.2009.2160p.UHD",
                                                    "Up.2009.2160p.UHD.mkv")))

    def test_both_picked_but_one_changed_after_the_scan(self):
        self.down("Up.2009.1080p.BluRay/Up.2009.1080p.BluRay.mkv")
        self.down("Up.2009.2160p.UHD/Up.2009.2160p.UHD.mkv")
        self.scan()
        with open(os.path.join(self.inbox, "Up.2009.2160p.UHD", "Up.2009.2160p.UHD.mkv"),
                  "ab") as fh:
            fh.write(b"more")
        include = self.write_list("include.json", ["Up.2009.1080p.BluRay", "Up.2009.2160p.UHD"])
        code, _out, err = self.apply("--include", include)
        self.assertEqual(code, 0, err)
        # The 4K one is skipped, so the 1080p one gets the names of a movie on its own
        # (not "Up (2009) [4K]/Up (2009) - 1080p.mkv", which a later tidy would rename).
        self.assertEqual(sorted(listing(self.library)),
                         ["Up (2009) [1080p]/", "Up (2009) [1080p]/Up (2009) [1080p].mkv"])


def _tidy_plan(library, *flags):
    """What `plexfixer scan <library> <flags> --no-probe` plans (as tidy would apply it)."""
    from plexfixer import cli
    from plexfixer.fsview import RealFS
    from plexfixer.scan import scan_library
    args = cli.build_parser().parse_args(["scan", library, "--no-probe", "--no-fixes"] + list(flags))
    empty = tempfile.mkdtemp(prefix="plexfixer-intake-cfg-")
    try:
        settings = cli.make_settings(args, project_dir=empty)
    finally:
        shutil.rmtree(empty, True)
    scan = scan_library(RealFS(library), settings)
    return cli.build_plan(scan, settings, cli.holding_dir_for(library, settings),
                          "2026-01-01T00:00:00")


BLADE = "Blade.Runner.1982.Directors.Cut.1080p.BluRay.x264-GRP"
BLADE_NFO = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<movie>\n'
             b'  <title>Blade Runner</title>\n  <year>1982</year>\n'
             b'  <uniqueid type="imdb" default="true">tt0083658</uniqueid>\n</movie>\n')


class NamingParityTest(IntakeCase):
    """intake names == the names scan + tidy give the same movie inside the library."""

    def add_blade(self, root):
        folder = os.path.join(root, BLADE)
        make(os.path.join(folder, BLADE + ".mkv"))
        make(os.path.join(folder, BLADE + ".nfo"), data=BLADE_NFO)
        make(os.path.join(folder, BLADE + ".en.srt"), data=b"1\n00:00:01,000 --> 00:00:02,000\nHi\n")
        make(os.path.join(folder, "folder.jpg"), data=b"\xff\xd8 poster")

    def check_target(self, target, flags):
        sub = os.path.join(self.base, target)
        inbox, library, out = (os.path.join(sub, n) for n in ("Downloads", "Movies", "report"))
        os.makedirs(library)
        self.add_blade(inbox)
        # 1. The same download, inside a library of its own, through scan + tidy.
        inside = os.path.join(sub, "Inside")
        self.add_blade(inside)
        plan = _tidy_plan(inside, *flags)
        moves = sorted(op.dst for op in plan.operations if op.op == "move")
        # 2. intake.
        code, _o, err = self.run_cli("scan", inbox, "--library", library, "--out", out,
                                     "--no-probe", *flags)
        self.assertEqual(code, 0, err)
        with open(os.path.join(out, intake.PLAN_NAME), encoding="utf-8") as fh:
            item = json.load(fh)["items"][0]
        self.assertEqual(item["status"], "auto", item["reasons"])
        self.assertEqual(sorted(f["dst"] for f in item["files"]), moves, target)
        self.assertEqual(item["dst"], plan.layout[0].target_folder, target)
        code, _o, err = self.run_cli("apply", out, "--yes")
        self.assertEqual(code, 0, err)
        # 3. A later tidy of the library with the same settings changes nothing.
        after = _tidy_plan(library, *flags)
        self.assertEqual(len(after.layout), 1)
        self.assertFalse(after.layout[0].changed, (target, after.layout[0]))
        self.assertEqual([op for op in after.operations if op.op in ("move", "mkdir")], [], target)
        return item

    def test_every_target_with_an_id_tag(self):
        seen = set()
        for target in intake.TARGETS:
            with self.subTest(target=target):
                item = self.check_target(target, ["--target", target, "--id-tag", "imdb"])
                seen.add(item["dst"])
        self.assertGreater(len(seen), 2)            # the targets really name it differently

    def test_defaults(self):
        item = self.check_target("default", [])
        self.assertEqual(item["dst"], "Blade Runner (1982) {edition-Director's Cut} [1080p]")

    def test_no_quality_tags(self):
        item = self.check_target("plain", ["--no-quality-tags"])
        self.assertNotIn("1080p", item["dst"])


class CollectionTest(IntakeCase):
    def test_a_movie_of_a_series_goes_into_its_collection_folder(self):
        self.lib("Alien/Alien (1979) [1080p]/Alien (1979) [1080p].mkv")
        self.lib("Alien/Prometheus (2012) [1080p]/Prometheus (2012) [1080p].mkv")
        nfo = (b'<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>Aliens</title>'
               b'<year>1986</year><set><name>Alien Collection</name></set></movie>\n')
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.mkv")
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.nfo", data=nfo)
        item = self.items(self.scan())["Aliens.1986.1080p.BluRay"]
        self.assertEqual(item["status"], "auto", item["reasons"])
        self.assertEqual(item["dst"], "Alien/Aliens (1986) [1080p]")
        self.assertEqual(item["collection"], "Alien")
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(
            self.library, "Alien", "Aliens (1986) [1080p]", "Aliens (1986) [1080p].mkv")))
        after = _tidy_plan(self.library)
        self.assertEqual([op for op in after.operations if op.op in ("move", "mkdir")], [])
        code, _out, err = self.run_cli("undo", self.run_dirs()[0], "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(os.listdir(os.path.join(self.library, "Alien"))),
                         ["Alien (1979) [1080p]", "Prometheus (2012) [1080p]"])

    def test_a_new_series_folder_when_the_library_has_enough_of_it(self):
        nfo = (b'<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>{}</title>'
               b'<year>{}</year><set><name>Alien Collection</name></set></movie>\n')
        self.lib("Alien (1979) [1080p]/Alien (1979) [1080p].mkv")
        self.lib("Alien (1979) [1080p]/Alien (1979) [1080p].nfo",
                 data=nfo.replace(b"{}", b"Alien", 1).replace(b"{}", b"1979", 1))
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.mkv")
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.nfo",
                  data=nfo.replace(b"{}", b"Aliens", 1).replace(b"{}", b"1986", 1))
        item = self.items(self.scan())["Aliens.1986.1080p.BluRay"]
        self.assertEqual(item["status"], "auto", item["reasons"])
        self.assertEqual(item["dst"], "Alien/Aliens (1986) [1080p]")
        code, _out, err = self.apply()
        self.assertEqual(code, 0, err)
        # A later tidy moves the older movie into the series folder, never the new one.
        after = _tidy_plan(self.library)
        moved = [op.src for op in after.operations if op.op == "move"]
        self.assertTrue(moved)
        self.assertFalse([src for src in moved if src.startswith("Alien/Aliens (1986) [1080p]")], moved)

    def test_never_nests_inside_a_movie_folder_named_like_the_series(self):
        nfo = (b'<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>Aliens</title>'
               b'<year>1986</year><set><name>Alien Collection</name></set></movie>\n')
        lib_nfo = (b'<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>Alien</title>'
                   b'<year>1979</year><set><name>Alien Collection</name></set></movie>\n')
        self.lib("Alien/Alien.mkv")                       # an untidy movie folder named "Alien"
        self.lib("Alien/Alien.nfo", data=lib_nfo)
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.mkv")
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.nfo", data=nfo)
        item = self.items(self.scan())["Aliens.1986.1080p.BluRay"]
        self.assertFalse(item["dst"].startswith("Alien/"), item["dst"])
        self.assertEqual(item["status"], "review")
        self.assertIn("series", item["reason"])

    def test_no_collections_keeps_it_at_the_top(self):
        self.lib("Alien/Alien (1979) [1080p]/Alien (1979) [1080p].mkv")
        nfo = (b'<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>Aliens</title>'
               b'<year>1986</year><set><name>Alien Collection</name></set></movie>\n')
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.mkv")
        self.down("Aliens.1986.1080p.BluRay/Aliens.1986.1080p.BluRay.nfo", data=nfo)
        item = self.items(self.scan("--no-collections"))["Aliens.1986.1080p.BluRay"]
        self.assertEqual(item["dst"], "Aliens (1986) [1080p]")


class FixtureTest(IntakeCase):
    """tests/fixtures/intake/intake-plan.json (read by the Mac app's tests) matches the engine."""

    def test_fixture_has_the_fields_a_fresh_plan_has(self):
        path = os.path.join(os.path.dirname(__file__), "fixtures", "intake", "intake-plan.json")
        with open(path, encoding="utf-8") as fh:
            fixture = json.load(fh)
        self.add_matrix()
        self.down("Up.2009.1080p.BluRay/Up.2009.1080p.BluRay.mkv")
        self.down("Up.2009.2160p.UHD/Up.2009.2160p.UHD.mkv")
        fresh = self.scan()
        self.assertEqual(set(fixture), set(fresh))
        self.assertEqual(set(fixture["summary"]), set(fresh["summary"]))
        self.assertEqual(set(fixture["settings"]), set(fresh["settings"]))
        fresh_keys = set().union(*(set(i) for i in fresh["items"]))
        for item in fixture["items"]:
            self.assertTrue(set(item) <= fresh_keys, set(item) - fresh_keys)
            for f in item["files"]:
                self.assertEqual(set(f), {"src", "dst", "kind", "size", "mtime"})
        self.assertEqual(fixture["kind"], intake.PLAN_KIND)


if __name__ == "__main__":
    unittest.main()
