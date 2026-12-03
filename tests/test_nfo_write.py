"""Tests for plexfixer.nfo_write. No network and no real library.

Most tests build a small temporary library and a hand-made plan. The churn tests
at the end build an already-tidied library from tests/fixtures/nfo_write/
library.json, run the real scan (in a subprocess), add ids to the plan the way an
online lookup would, write the .nfo files and scan again: the second scan must
plan exactly what the first did (nothing to rename or move).
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
import xml.etree.ElementTree as ET

from plexfixer import nfo as nfo_mod
from plexfixer import nfo_write
from plexfixer.tv.scan import parse_tvshow_nfo

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures", "nfo_write")
VIDEO_SIZE = 200 * 1024 * 1024          # sparse: takes no disk space
EPISODE_SIZE = 100 * 1024 * 1024


def _sparse(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)


def _sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _snapshot(root):
    """{relpath: size} of every file under root."""
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(dirpath, name)
            out[os.path.relpath(p, root)] = os.path.getsize(p)
    return out


def run(argv):
    """nfo_write.main in-process: (exit code, events, stdout text, stderr text)."""
    out, err = io.StringIO(), io.StringIO()
    code = nfo_write.main(argv, stdout=out, stderr=err)
    events = []
    for line in out.getvalue().splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return code, events, out.getvalue(), err.getvalue()


# ---------------------------------------------------------------------------
# hand-made plans
# ---------------------------------------------------------------------------

def movie(folder, video=None, imdb="tt0113277", tmdb=949, title="Heat", year=1995,
          collection=None, edition=None, confidence="medium", target_folder=None,
          target_video=None, shared=False, disc=False, size=2048, make=True):
    return {"folder": folder, "video": video or folder + ".mkv", "imdb": imdb, "tmdb": tmdb,
            "title": title, "year": year, "collection": collection, "edition": edition,
            "confidence": confidence, "target_folder": target_folder,
            "target_video": target_video, "shared": shared, "disc": disc, "size": size,
            "make": make}


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-nfo-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = os.path.realpath(self.tmp)
        self.root = os.path.join(self.base, "Movies")
        self.holding = os.path.join(self.base, "_Plex Fixer Holding")
        self.report = os.path.join(self.base, "report")
        os.makedirs(self.root)
        os.makedirs(self.report)

    def build(self, movies, target="kodi", removed=()):
        units, layout, identities, members = [], [], {}, []
        for m in movies:
            uid = (m["folder"] + "/" if m["folder"] else "") + m["video"]
            if m["make"]:
                path = os.path.join(self.root, m["folder"], m["video"])
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as fh:
                    fh.write(b"\0" * m["size"])
            units.append({"id": uid, "folder_relpath": m["folder"],
                          "videos": [{"relpath": uid, "name": m["video"], "size": m["size"]}],
                          "shared_folder": m["shared"], "disc_structure": m["disc"]})
            identities[uid] = {"key": "x:" + uid, "title": m["title"], "year": m["year"],
                               "edition": m["edition"], "imdb_id": m["imdb"],
                               "tmdb_id": m["tmdb"], "collection": m["collection"],
                               "collection_id": None, "source": "online",
                               "confidence": m["confidence"], "notes": []}
            tf = m["target_folder"] if m["target_folder"] is not None else m["folder"]
            tv = m["target_video"] or m["video"]
            layout.append({"unit_id": uid, "title": m["title"], "year": m["year"],
                           "current_folder": m["folder"], "target_folder": tf,
                           "target_video_names": [tv], "changed": tf != m["folder"]})
            if uid in removed:
                members.append({"unit_id": uid, "action": "remove"})
        plan = {"root": self.root, "holding_dir": self.holding, "version": 1,
                "settings": {"target": target} if target else {},
                "scan": {"units": units}, "identities": identities, "layout": layout,
                "groups": [{"members": members}] if members else [], "operations": []}
        with open(os.path.join(self.report, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump(plan, fh, ensure_ascii=False)
        return plan

    def fetch(self, *extra):
        return run(["fetch", self.report, "--yes", "--json-progress"] + list(extra))

    def nfo_path(self, folder, stem=None):
        return os.path.join(self.root, folder, (stem or folder) + ".nfo")

    def done(self, events):
        dones = [e for e in events if e.get("event") == "done"]
        self.assertEqual(len(dones), 1, events)
        return dones[0]


class WriteTests(LibraryCase):
    def test_writes_only_where_missing_and_leaves_an_existing_nfo_alone(self):
        self.build([movie("Heat (1995)"),
                    movie("Alien (1979)", imdb="tt0078748", tmdb=348, title="Alien", year=1979),
                    movie("Ronin (1998)", imdb="tt0122690", tmdb=8195, title="Ronin", year=1998)])
        existing = self.nfo_path("Alien (1979)")
        shutil.copy(os.path.join(FIXTURES, "existing_movie.nfo"), existing)
        movie_nfo = os.path.join(self.root, "Ronin (1998)", "movie.nfo")
        with open(movie_nfo, "w", encoding="utf-8") as fh:
            fh.write("<movie><title>Ronin</title></movie>\n")
        before = {p: _sha(p) for p in (existing, movie_nfo)}
        code, events, _, _ = self.fetch()
        self.assertEqual(code, 0)
        done = self.done(events)
        self.assertEqual(done["command"], "nfo-fetch")
        self.assertEqual(done["summary"]["created"], 1)
        self.assertEqual(done["summary"]["already_there"], 2)
        self.assertTrue(os.path.isfile(self.nfo_path("Heat (1995)")))
        self.assertEqual({p: _sha(p) for p in before}, before)
        self.assertFalse(os.path.exists(os.path.join(self.root, "Alien (1979)", "Alien (1979) (2).nfo")))
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "Ronin (1998)"))),
                         ["Ronin (1998).mkv", "movie.nfo"])

    def test_any_other_nfo_in_the_folder_counts_as_existing(self):
        # A precaution: a scan reads a folder's only .nfo as the movie's, whatever its
        # name, so a second one could change which file the scan reads. Leave it alone.
        self.build([movie("Heat (1995)")])
        with open(os.path.join(self.root, "Heat (1995)", "Release.NFO"), "w") as fh:
            fh.write("scene release info\n")
        code, events, _, _ = self.fetch()
        self.assertEqual(code, 0)
        self.assertEqual(self.done(events)["summary"]["created"], 0)
        self.assertFalse(os.path.exists(self.nfo_path("Heat (1995)")))

    def test_xml_parses_and_round_trips_through_plexfixer_nfo(self):
        self.build([movie("Kung Fu Panda (2008)", imdb="tt0441773", tmdb=9502,
                          title="Kung Fu Panda", year=2008, collection="Kung Fu Panda",
                          edition="Director's Cut")])
        code, _, _, _ = self.fetch()
        self.assertEqual(code, 0)
        path = self.nfo_path("Kung Fu Panda (2008)")
        with open(path, "rb") as fh:
            data = fh.read()
        self.assertTrue(data.startswith(
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'))
        root = ET.fromstring(data)
        self.assertEqual(root.tag, "movie")
        self.assertEqual([c.tag for c in root],
                         ["title", "year", "uniqueid", "uniqueid", "set", "edition"])
        ids = {u.get("type"): (u.text, u.get("default")) for u in root.findall("uniqueid")}
        self.assertEqual(ids, {"imdb": ("tt0441773", "true"), "tmdb": ("9502", None)})
        self.assertEqual(root.find("set/name").text, "Kung Fu Panda")
        info = nfo_mod.parse_nfo(data, "x.nfo")
        self.assertIsNone(info.error)
        self.assertEqual((info.title, info.year, info.imdb_id, info.tmdb_id, info.set_name,
                          info.edition),
                         ("Kung Fu Panda", 2008, "tt0441773", 9502, "Kung Fu Panda",
                          "Director's Cut"))

    def test_empty_elements_are_left_out_and_text_is_escaped(self):
        self.build([movie("Tom & Jerry (2021)", imdb=None, tmdb=587807,
                          title="Tom & Jerry <The Movie>", year=2021)])
        code, _, _, _ = self.fetch()
        self.assertEqual(code, 0)
        with open(self.nfo_path("Tom & Jerry (2021)"), "rb") as fh:
            data = fh.read()
        self.assertIn(b"Tom &amp; Jerry &lt;The Movie&gt;", data)
        root = ET.fromstring(data)
        self.assertEqual([c.tag for c in root], ["title", "year", "uniqueid"])
        self.assertEqual(root.find("uniqueid").get("type"), "tmdb")
        self.assertEqual(root.find("uniqueid").get("default"), "true")
        self.assertEqual(root.find("title").text, "Tom & Jerry <The Movie>")

    def test_movie_nfo_xml_without_year_or_set(self):
        data = nfo_write.movie_nfo_xml("Solaris", None, None, 593, None, "  ")
        self.assertNotIn(b"<year>", data)
        self.assertNotIn(b"<set>", data)
        self.assertNotIn(b"<edition>", data)
        self.assertNotIn(b"imdb", data)

    def test_left_alone_cases(self):
        self.build([
            movie("No Ids (2000)", imdb=None, tmdb=None, title="No Ids", year=2000),
            movie("", video="Loose (2001).mkv", title="Loose", year=2001),
            movie("Shared", video="Shared A (2002).mkv", shared=True, title="Shared A", year=2002),
            movie("Disc (2003)", disc=True, title="Disc", year=2003),
            movie("Unsure (2004)", confidence="low", title="Unsure", year=2004),
            movie("Repeat (2005)", title="Repeat", year=2005),
            movie("old name", video="old.name.mkv", target_folder="Pending (2006)",
                  target_video="Pending (2006).mkv", title="Pending", year=2006),
            movie("Gone (2007)", make=False, title="Gone", year=2007),
        ], removed=("Repeat (2005)/Repeat (2005).mkv",))
        before = _snapshot(self.root)
        code, events, _, _ = self.fetch()
        self.assertEqual(code, 0)
        done = self.done(events)
        self.assertEqual(done["summary"]["created"], 0)
        reasons = {s["title"]: s["reason"] for s in done["skipped"]}
        self.assertIn("no IMDb or TMDB id", reasons["No Ids (2000)"])
        self.assertIn("loose", reasons["Loose (2001)"])
        self.assertIn("more than one movie", reasons["Shared A (2002)"])
        self.assertIn("disc rip", reasons["Disc (2003)"])
        self.assertIn("not sure", reasons["Unsure (2004)"])
        self.assertIn("removes", reasons["Repeat (2005)"])
        self.assertIn("tidy-up still has to", reasons["Pending (2006)"])
        self.assertIn("not there", reasons["Gone (2007)"])
        self.assertEqual(_snapshot(self.root), before)
        self.assertIsNone(done["run_dir"])
        self.assertFalse(os.path.exists(self.holding), "no empty run folder for 0 files")

    def test_holding_folder_inside_the_library_works(self):
        # A library at the top of a drive keeps its holding folder inside it.
        self.holding = os.path.join(self.root, "_Plex Fixer Holding")
        self.build([movie("Heat (1995)", edition="Theatrical")])
        code, events, _, err = self.fetch()
        self.assertEqual(code, 0, err)
        done = self.done(events)
        self.assertEqual(done["summary"]["created"], 1)
        self.assertEqual(os.path.dirname(done["run_dir"]), self.holding)
        with open(self.nfo_path("Heat (1995)"), "rb") as fh:
            self.assertNotIn(b"<edition>", fh.read(), "Theatrical is no edition")
        code, events, _, _ = run(["undo", done["run_dir"], "--yes", "--json-progress"])
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.nfo_path("Heat (1995)")))

    def test_preview_changes_nothing(self):
        self.build([movie("Heat (1995)")])
        before = _snapshot(self.root)
        code, events, _, _ = run(["fetch", self.report, "--json-progress"])
        self.assertEqual(code, 0)
        done = self.done(events)
        self.assertTrue(done["preview"])
        self.assertEqual([i["dst"] for i in done["preview_items"]], ["Heat (1995)/Heat (1995).nfo"])
        self.assertEqual(_snapshot(self.root), before)
        self.assertFalse(os.path.exists(self.holding))

    def test_done_event_has_the_artwork_shape_and_journal(self):
        self.build([movie("Heat (1995)")])
        code, events, _, _ = self.fetch()
        self.assertEqual(code, 0)
        done = self.done(events)
        for key in ("command", "exit", "report_dir", "plan", "preview", "run_dir", "journal",
                    "result", "skipped", "summary"):
            self.assertIn(key, done)
        self.assertFalse(done["preview"])
        run_dir = done["run_dir"]
        self.assertTrue(os.path.basename(run_dir).endswith(" nfo"))
        self.assertEqual(os.path.dirname(run_dir), self.holding)
        self.assertEqual(done["journal"], os.path.join(run_dir, "plex-fixer-nfo-undo.jsonl"))
        with open(done["journal"], encoding="utf-8") as fh:
            lines = [json.loads(l) for l in fh]
        self.assertEqual(lines[0]["type"], "header")
        self.assertEqual(lines[0]["kind"], "nfo")
        self.assertEqual(lines[0]["library"], self.root)
        self.assertTrue(lines[0]["created_at"])
        created = [l for l in lines if l["type"] == "created"]
        self.assertEqual(len(created), 1)
        path = self.nfo_path("Heat (1995)")
        self.assertEqual(created[0]["path"], "Heat (1995)/Heat (1995).nfo")
        self.assertEqual(created[0]["size"], os.path.getsize(path))
        self.assertEqual(created[0]["sha256"], _sha(path))
        self.assertTrue(os.path.isfile(done["result"]))
        self.assertTrue([e for e in events if e.get("event") == "progress"])

    def test_two_runs_get_two_run_folders(self):
        self.build([movie("Heat (1995)"),
                    movie("Ronin (1998)", imdb="tt0122690", tmdb=8195, title="Ronin", year=1998)])
        self.fetch()
        os.remove(self.nfo_path("Ronin (1998)"))       # (test only) make room for a second run
        _, events, _, _ = self.fetch()
        runs = sorted(os.listdir(self.holding))
        self.assertEqual(len(runs), 2, runs)

    def test_rerun_is_idempotent(self):
        self.build([movie("Heat (1995)"),
                    movie("Ronin (1998)", imdb="tt0122690", tmdb=8195, title="Ronin", year=1998)])
        code, events, _, _ = self.fetch()
        self.assertEqual(self.done(events)["summary"]["created"], 2)
        snap = {p: _sha(os.path.join(self.root, p)) for p in _snapshot(self.root)}
        runs = os.listdir(self.holding)
        code, events, _, _ = self.fetch()
        self.assertEqual(code, 0)
        done = self.done(events)
        self.assertEqual(done["summary"]["created"], 0)
        self.assertEqual(done["summary"]["already_there"], 2)
        self.assertIsNone(done["run_dir"])
        self.assertEqual({p: _sha(os.path.join(self.root, p)) for p in _snapshot(self.root)}, snap)
        self.assertEqual(os.listdir(self.holding), runs, "no new (empty) run folder")

    def test_colon_path_and_nfd_title(self):
        nfd_folder = unicodedata.normalize("NFD", "Amélie: Le Fabuleux Destin (2001)")
        self.build([movie("Mission: Impossible (1996)", imdb="tt0117060", tmdb=954,
                          title="Mission: Impossible", year=1996),
                    movie(nfd_folder, imdb="tt0211915", tmdb=194,
                          title=unicodedata.normalize("NFD", "Amélie: Le Fabuleux Destin"),
                          year=2001)])
        code, events, _, err = self.fetch()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.done(events)["summary"]["created"], 2, events)
        self.assertTrue(os.path.isfile(self.nfo_path("Mission: Impossible (1996)")))
        listing = os.listdir(os.path.join(self.root, nfd_folder))
        nfo_names = [n for n in listing if n.endswith(".nfo")]
        self.assertEqual(len(nfo_names), 1)
        # Named after the video as it is spelled on the drive.
        self.assertEqual(nfo_names[0], nfd_folder + ".nfo")
        with open(os.path.join(self.root, nfd_folder, nfo_names[0]), "rb") as fh:
            info = nfo_mod.parse_nfo(fh.read(), "x.nfo")
        self.assertEqual(info.title, unicodedata.normalize("NFC", "Amélie: Le Fabuleux Destin"))
        self.assertEqual(info.imdb_id, "tt0211915")
        # Undo copes with both as well.
        done = self.done(events)
        code, events, _, _ = run(["undo", done["run_dir"], "--yes", "--json-progress"])
        self.assertEqual(code, 0)
        self.assertEqual(self.done(events)["summary"]["moved"], 2)
        self.assertFalse(os.path.exists(self.nfo_path("Mission: Impossible (1996)")))

    def test_does_not_overwrite_a_file_that_appears_at_the_last_moment(self):
        self.build([movie("Heat (1995)")])
        with open(os.path.join(self.report, "plan.json"), encoding="utf-8") as fh:
            sel = nfo_write.select_movies(json.load(fh))
        self.assertEqual(len(sel.jobs), 1)
        target = self.nfo_path("Heat (1995)")
        with open(target, "w") as fh:
            fh.write("mine")
        journal = nfo_write.Journal(self.holding, {"kind": "nfo"}, None)
        result = nfo_write.WriteResult()
        nfo_write._write_one(self.root, sel.jobs[0], journal, 1, result)
        journal.close()
        self.assertEqual(result.created, [])
        with open(target) as fh:
            self.assertEqual(fh.read(), "mine")


class TargetTests(LibraryCase):
    def test_target_plex_refuses(self):
        self.build([movie("Heat (1995)")], target="plex")
        before = _snapshot(self.root)
        code, events, _, _ = self.fetch()
        self.assertEqual(code, 2)
        err = [e for e in events if e.get("event") == "error"]
        self.assertEqual(len(err), 1)
        self.assertIn("Plex", err[0]["message"])
        self.assertEqual(_snapshot(self.root), before)
        self.assertFalse(os.path.exists(self.holding))

    def test_target_flag_plex_refuses_even_for_a_kodi_report(self):
        self.build([movie("Heat (1995)")], target="kodi")
        code, events, _, _ = self.fetch("--target", "plex")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.nfo_path("Heat (1995)")))

    def test_kodi_flag_on_a_plex_report_refuses(self):
        self.build([movie("Heat (1995)")], target="plex")
        code, events, _, _ = self.fetch("--target", "kodi")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.nfo_path("Heat (1995)")))

    def test_report_without_a_target_needs_the_flag(self):
        self.build([movie("Heat (1995)")], target=None)
        code, _, _, _ = self.fetch()
        self.assertEqual(code, 2)
        code, _, _, _ = self.fetch("--target", "jellyfin")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(self.nfo_path("Heat (1995)")))

    def test_infuse_and_generic_refuse_jellyfin_and_emby_work(self):
        for target, ok in (("infuse", False), ("generic", False), ("jellyfin", True),
                           ("emby", True)):
            with self.subTest(target=target):
                self.build([movie("Heat (1995)")], target=target)
                code, _, _, _ = self.fetch()
                self.assertEqual(code == 0, ok)
                path = self.nfo_path("Heat (1995)")
                self.assertEqual(os.path.exists(path), ok)
                if os.path.exists(path):
                    os.remove(path)


class UndoTests(LibraryCase):
    def test_undo_moves_only_unchanged_files_and_leaves_edited_ones(self):
        self.build([movie("Heat (1995)"),
                    movie("Ronin (1998)", imdb="tt0122690", tmdb=8195, title="Ronin", year=1998)])
        _, events, _, _ = self.fetch()
        run_dir = self.done(events)["run_dir"]
        edited = self.nfo_path("Ronin (1998)")
        with open(edited, "a", encoding="utf-8") as fh:
            fh.write("<!-- my own note -->\n")
        edited_sha = _sha(edited)
        # preview first: nothing moves
        code, events, _, _ = run(["undo", run_dir, "--json-progress"])
        self.assertEqual(code, 0)
        self.assertEqual([i["src"] for i in self.done(events)["preview_items"]],
                         ["Heat (1995)/Heat (1995).nfo"])
        self.assertTrue(os.path.exists(self.nfo_path("Heat (1995)")))
        code, events, _, _ = run(["undo", run_dir, "--yes", "--json-progress"])
        self.assertEqual(code, 0)
        done = self.done(events)
        self.assertEqual(done["command"], "nfo-undo")
        self.assertEqual(done["summary"]["moved"], 1)
        self.assertEqual(done["summary"]["left_alone"], 1)
        self.assertFalse(os.path.exists(self.nfo_path("Heat (1995)")))
        parked = os.path.join(run_dir, nfo_write.TAKEN_OUT_DIR, "Heat (1995)", "Heat (1995).nfo")
        self.assertTrue(os.path.isfile(parked), "moved into the run folder, not deleted")
        self.assertEqual(_sha(edited), edited_sha)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "Ronin (1998)", "Ronin (1998).mkv")))
        # running it again is harmless
        code, events, _, _ = run(["undo", run_dir, "--yes", "--json-progress"])
        self.assertEqual(code, 0)
        self.assertEqual(self.done(events)["summary"]["moved"], 0)
        self.assertEqual(_sha(edited), edited_sha)

    def test_undo_refuses_another_kind_of_undo_list(self):
        run_dir = os.path.join(self.base, "run")
        os.makedirs(run_dir)
        with open(os.path.join(run_dir, nfo_write.JOURNAL_NAME), "w") as fh:
            fh.write(json.dumps({"type": "header", "kind": "artwork", "library": self.root}) + "\n")
        code, _, _, _ = run(["undo", run_dir, "--yes", "--json-progress"])
        self.assertEqual(code, 2)

    def test_history_reads_the_journal_like_an_artwork_run(self):
        # Integration: cli._artwork_run can describe an nfo run as-is.
        from plexfixer import cli
        self.build([movie("Heat (1995)")])
        _, events, _, _ = self.fetch()
        done = self.done(events)
        info = cli._artwork_run(done["run_dir"], done["journal"])
        self.assertEqual(info["items"], 1)
        self.assertEqual(info["library"], self.root)
        self.assertFalse(info["undone"])
        run(["undo", done["run_dir"], "--yes"])
        self.assertTrue(cli._artwork_run(done["run_dir"], done["journal"])["undone"])


# ---------------------------------------------------------------------------
# TV: tvshow.nfo
# ---------------------------------------------------------------------------

class TvCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-nfo-tv-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = os.path.realpath(self.tmp)
        self.root = os.path.join(self.base, "TV")
        self.holding = os.path.join(self.base, "_Plex Fixer Holding")
        self.report = os.path.join(self.base, "report")
        os.makedirs(self.root)
        os.makedirs(self.report)

    def build(self, shows, target="kodi"):
        out = []
        for s in shows:
            eps = []
            for ep in s["episodes"]:
                cur = ep if isinstance(ep, str) else ep[0]
                tgt = ep if isinstance(ep, str) else ep[1]
                _sparse(os.path.join(self.root, cur), 1024)
                eps.append({"id": cur, "current": cur, "target": tgt, "action": "keep"})
            out.append({"id": "show:" + s["title"].lower(), "title": s["title"],
                        "year": s.get("year"), "tvmaze_id": s.get("tvmaze"),
                        "tvdb_id": s.get("tvdb"), "target_folder": s["folder"],
                        "current_folders": [s["folder"]],
                        "seasons": [{"season": 1, "episodes": eps}]})
        plan = {"kind": "tv-plan", "version": 1, "root": self.root, "holding_dir": self.holding,
                "settings": {"target": target, "library_type": "tv"}, "shows": out,
                "operations": []}
        with open(os.path.join(self.report, "tv-plan.json"), "w", encoding="utf-8") as fh:
            json.dump(plan, fh)

    def test_tvshow_nfo_written_with_ids_and_undo(self):
        self.build([
            {"title": "Breaking Bad", "year": 2008, "tvdb": 81189, "tvmaze": 169,
             "folder": "Breaking Bad (2008)",
             "episodes": ["Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e01.mkv"]},
            {"title": "Only Maze", "year": 2010, "tvmaze": 5,
             "folder": "Only Maze (2010)",
             "episodes": ["Only Maze (2010)/Season 01/Only Maze (2010) - s01e01.mkv"]},
            {"title": "No Ids", "year": 2011, "folder": "No Ids (2011)",
             "episodes": ["No Ids (2011)/Season 01/No Ids (2011) - s01e01.mkv"]},
            {"title": "Pending", "year": 2012, "tvdb": 7, "folder": "Pending (2012)",
             "episodes": [("pending.s01e01.mkv", "Pending (2012)/Season 01/Pending (2012) - s01e01.mkv")]},
        ])
        os.makedirs(os.path.join(self.root, "Pending (2012)"), exist_ok=True)
        code, events, _, err = run(["fetch", self.report, "--yes", "--json-progress"])
        self.assertEqual(code, 0, err)
        done = [e for e in events if e.get("event") == "done"][0]
        self.assertEqual(done["summary"]["created"], 2)
        self.assertEqual(done["summary"]["library_type"], "tv")
        path = os.path.join(self.root, "Breaking Bad (2008)", "tvshow.nfo")
        with open(path, "rb") as fh:
            data = fh.read()
        root = ET.fromstring(data)
        self.assertEqual(root.tag, "tvshow")
        ids = {u.get("type"): u.text for u in root.findall("uniqueid")}
        self.assertEqual(ids, {"tvdb": "81189", "tvmaze": "169"})
        info = parse_tvshow_nfo(data)
        self.assertEqual((info["title"], info["year"], info["ids"]),
                         ("Breaking Bad", 2008, {"tvdb": "81189"}))
        maze = ET.parse(os.path.join(self.root, "Only Maze (2010)", "tvshow.nfo")).getroot()
        self.assertEqual(maze.find("uniqueid").get("type"), "tvmaze")
        self.assertEqual(maze.find("uniqueid").get("default"), "true")
        self.assertFalse(os.path.exists(os.path.join(self.root, "No Ids (2011)", "tvshow.nfo")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "Pending (2012)", "tvshow.nfo")))
        # idempotent
        code, events, _, _ = run(["fetch", self.report, "--yes", "--json-progress"])
        self.assertEqual([e for e in events if e.get("event") == "done"][0]["summary"]["created"], 0)
        # undo
        code, events, _, _ = run(["undo", done["run_dir"], "--yes", "--json-progress"])
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(path))

    def test_tv_plex_refuses(self):
        self.build([{"title": "Breaking Bad", "year": 2008, "tvdb": 81189,
                     "folder": "Breaking Bad (2008)",
                     "episodes": ["Breaking Bad (2008)/Season 01/Breaking Bad (2008) - s01e01.mkv"]}],
                   target="plex")
        code, _, _, _ = run(["fetch", self.report, "--yes", "--json-progress"])
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(self.root, "Breaking Bad (2008)", "tvshow.nfo")))


# ---------------------------------------------------------------------------
# Churn: a rescan after writing the .nfo files plans nothing new
# ---------------------------------------------------------------------------

def _engine(args, home, timeout=300):
    # A throwaway home folder: without one the scan reads fixes.json / config.local.json
    # and writes its cache in the Plex Fixer folder itself (the owner's real settings).
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PLEXFIXER_HOME=home)
    env.pop("PLEXFIXER_CONFIG_DIR", None)
    env.pop("PLEXFIXER_CACHE_DIR", None)
    proc = subprocess.run([sys.executable, "-B", "-m"] + list(args), cwd=PROJECT, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout)
    if proc.returncode != 0:
        raise AssertionError("engine failed ({}): {}\n{}".format(proc.returncode, args,
                                                                 proc.stderr[-3000:]))
    return proc


def _ops(plan):
    return sorted((o.get("op"), o.get("src"), o.get("dst")) for o in plan.get("operations") or [])


class ChurnTests(unittest.TestCase):
    """The real scan, before and after: adding the .nfo files must not change any plan."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(FIXTURES, "library.json"), encoding="utf-8") as fh:
            cls.spec = json.load(fh)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-nfo-churn-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = os.path.realpath(self.tmp)
        self.home = os.path.join(self.base, "home")

    def test_movie_rescan_has_no_renames_after_writing_nfos(self):
        root = os.path.join(self.base, "Movies")
        for m in self.spec["movies"]:
            rel = unicodedata.normalize("NFD", m["path"]) if m.get("nfd") else m["path"]
            _sparse(os.path.join(root, rel), VIDEO_SIZE)
            if m.get("existing_nfo"):
                shutil.copy(os.path.join(FIXTURES, m["existing_nfo"]),
                            os.path.join(root, os.path.splitext(rel)[0] + ".nfo"))
        rep1, rep2 = os.path.join(self.base, "rep1"), os.path.join(self.base, "rep2")
        _engine(["plexfixer", "scan", root, "--no-open", "--no-probe", "--quiet",
                 "--target", "kodi", "--out", rep1], self.home)
        plan_path = os.path.join(rep1, "plan.json")
        with open(plan_path, encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertEqual(_ops(plan), [], "the fixture library is not tidy for Kodi")
        # Add the ids the way an online lookup would (the scan itself is offline).
        by_path = {unicodedata.normalize("NFC", m["path"]): m for m in self.spec["movies"]}
        for uid, ident in plan["identities"].items():
            m = by_path.get(unicodedata.normalize("NFC", uid))
            self.assertIsNotNone(m, uid)
            if m.get("existing_nfo"):
                continue
            ident["title"] = m["title"]
            ident["imdb_id"] = m.get("imdb")
            ident["tmdb_id"] = m.get("tmdb")
            if m.get("collection"):                 # a lone member of a collection
                ident["collection"] = m["collection"]
            if m.get("imdb") or m.get("tmdb"):
                ident["source"], ident["confidence"] = "online", "high"
        with open(plan_path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh, ensure_ascii=False)
        before = _snapshot(root)
        code, events, _, err = run(["fetch", rep1, "--yes", "--json-progress"])
        self.assertEqual(code, 0, err)
        done = [e for e in events if e.get("event") == "done"][0]
        with_ids = [m for m in self.spec["movies"]
                    if (m.get("imdb") or m.get("tmdb")) and not m.get("existing_nfo")]
        self.assertEqual(done["summary"]["created"], len(with_ids), done)
        self.assertEqual(done["summary"]["already_there"], 1)
        added = set(_snapshot(root)) - set(before)
        self.assertEqual(len(added), len(with_ids))
        self.assertTrue(all(p.endswith(".nfo") for p in added))

        _engine(["plexfixer", "scan", root, "--no-open", "--no-probe", "--quiet",
                 "--target", "kodi", "--out", rep2], self.home)
        with open(os.path.join(rep2, "plan.json"), encoding="utf-8") as fh:
            plan2 = json.load(fh)
        self.assertEqual(_ops(plan2), [], "the new .nfo files made the scan plan changes")
        renamed = [it for it in plan2["layout"] if it.get("changed")]
        self.assertEqual(renamed, [])
        # The scan now reads the ids from the new files.
        got = {i["title"]: (i["imdb_id"], i["tmdb_id"], i["source"])
               for i in plan2["identities"].values()}
        self.assertEqual(got["Heat"], ("tt0113277", 949, "nfo"))
        self.assertEqual(got["Mission: Impossible"], ("tt0117060", 954, "nfo"))
        self.assertEqual(got[unicodedata.normalize("NFC", "Amélie")], ("tt0211915", 194, "nfo"))
        self.assertEqual(got["Solaris"], (None, 593, "nfo"))
        # Collection and edition read back the same.
        colls = {i["title"]: (i["collection"], i["edition"]) for i in plan2["identities"].values()}
        self.assertEqual(colls["Kung Fu Panda 2"][0], "Kung Fu Panda")
        self.assertEqual(colls["Blade Runner"][1], "Final Cut")
        self.assertEqual(colls["Solaris"][0], "Solaris")      # " Collection" is dropped by the scan
        # The second run (from the new report) adds nothing.
        code, events, _, _ = run(["fetch", rep2, "--yes", "--json-progress"])
        self.assertEqual([e for e in events if e.get("event") == "done"][0]["summary"]["created"], 0)

    def test_tv_rescan_has_no_changes_after_writing_tvshow_nfos(self):
        root = os.path.join(self.base, "TV")
        for show in self.spec["shows"]:
            for ep in show["episodes"]:
                _sparse(os.path.join(root, ep), EPISODE_SIZE)
        rep1, rep2 = os.path.join(self.base, "tv1"), os.path.join(self.base, "tv2")
        _engine(["plexfixer.tv", "scan", root, "--no-probe", "--target", "kodi", "--out", rep1], self.home)
        plan_path = os.path.join(rep1, "tv-plan.json")
        with open(plan_path, encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertEqual(_ops(plan), [], "the fixture TV library is not tidy for Kodi")
        by_title = {s["title"]: s for s in self.spec["shows"]}
        for show in plan["shows"]:
            s = by_title[show["title"]]
            show["tvdb_id"], show["tvmaze_id"] = s.get("tvdb"), s.get("tvmaze")
        with open(plan_path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        code, events, _, err = run(["fetch", rep1, "--yes", "--json-progress"])
        self.assertEqual(code, 0, err)
        done = [e for e in events if e.get("event") == "done"][0]
        self.assertEqual(done["summary"]["created"], 2, done)
        _engine(["plexfixer.tv", "scan", root, "--no-probe", "--target", "kodi", "--out", rep2], self.home)
        with open(os.path.join(rep2, "tv-plan.json"), encoding="utf-8") as fh:
            plan2 = json.load(fh)
        self.assertEqual(_ops(plan2), [], "the new tvshow.nfo files made the scan plan changes")
        tvdb = {s["title"]: s["tvdb_id"] for s in plan2["shows"]}
        self.assertEqual(tvdb["Breaking Bad"], 81189)


if __name__ == "__main__":
    unittest.main()
