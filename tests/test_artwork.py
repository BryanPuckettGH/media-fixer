"""Tests for plexfixer.artwork. No real network and no real library.

Every run gets a fake http_get that answers with tiny fake JPEG/PNG bytes, a
temporary movie folder and a temporary PLEXFIXER_HOME (so no real keys are read).
"""
import errno
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from plexfixer import artwork, online

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures", "artwork")

TMDB_KEY = "0123456789abcdef0123456789abcdef"
FANART_KEY = "fedcba9876543210fedcba9876543210"


# ---------------------------------------------------------------------------
# fake pictures
# ---------------------------------------------------------------------------

def fake_jpeg(seed="x", width=600, height=900, size=3000):
    """A tiny but well-formed-looking JPEG: SOI, APP0, SOF0 (with the size), filler, EOI."""
    app0 = b"\xff\xe0" + (16).to_bytes(2, "big") + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = (b"\xff\xc0" + (17).to_bytes(2, "big") + b"\x08" + height.to_bytes(2, "big")
           + width.to_bytes(2, "big") + b"\x03" + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01")
    sos = b"\xff\xda" + (12).to_bytes(2, "big") + b"\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00"
    head = b"\xff\xd8" + app0 + sof + sos
    filler = (hashlib.sha256(seed.encode()).digest() * (size // 32 + 2)).replace(b"\xff", b"\x00")
    body = head + filler
    return body[:max(size - 2, len(head))] + b"\xff\xd9"


def fake_png(seed="x", width=800, height=310, size=2500):
    ihdr = (b"\x00\x00\x00\x0dIHDR" + width.to_bytes(4, "big") + height.to_bytes(4, "big")
            + b"\x08\x06\x00\x00\x00" + b"\x00\x00\x00\x00")
    filler = hashlib.sha256(seed.encode()).digest() * (size // 32 + 2)
    head = b"\x89PNG\r\n\x1a\n" + ihdr
    iend = b"\x00\x00\x00\x00IEND\xaeB`\x82"
    return (head + filler)[:max(size - len(iend), len(head))] + iend


class FakeHttp:
    """Answers from routes (first substring match wins); records every call.

    A route answer may be (status, body), an exception to raise, or a function
    url -> (status, body). Unknown URLs fail the test loudly.
    """

    def __init__(self, routes=None):
        self.routes = list(routes or [])
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append(url)
        for needle, answer in self.routes:
            if needle in url:
                if isinstance(answer, BaseException):
                    raise answer
                return answer(url) if callable(answer) else answer
        raise AssertionError("unexpected URL: " + url)


def metahub_routes():
    """Fake metahub: a different picture for every movie and kind."""
    def answer(url):
        parts = url.split("/")
        kind, imdb = parts[3], parts[5]
        if kind == "logo":
            return 200, fake_png(seed=imdb + kind)
        return 200, fake_jpeg(seed=imdb + kind)
    return [("images.metahub.space/", answer)]


# ---------------------------------------------------------------------------
# a temporary library + plan
# ---------------------------------------------------------------------------

def movie(folder, video=None, size=2048, imdb="tt0113277", tmdb=None, missing=("poster",),
          target_folder=None, target_video=None, art=(), shared=False, disc=False, title=None):
    video = video or folder + ".mkv"
    return {"folder": folder, "video": video, "size": size, "imdb": imdb, "tmdb": tmdb,
            "missing": list(missing), "target_folder": target_folder,
            "target_video": target_video, "art": list(art), "shared": shared, "disc": disc,
            "title": title or folder.split(" (")[0]}


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pf-artwork-")
        self.base = os.path.realpath(self.tmp)
        self.root = os.path.join(self.base, "Movies")
        self.holding = os.path.join(self.base, "_Plex Fixer Holding")
        self.home = os.path.join(self.base, "home")
        self.report = os.path.join(self.base, "report")
        for d in (self.root, self.home, self.report):
            os.makedirs(d)
        patcher = mock.patch.object(artwork, "_sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher2 = mock.patch.object(online, "_sleep", lambda s: None)
        patcher2.start()
        self.addCleanup(patcher2.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    # -- building ---------------------------------------------------------------
    def build(self, movies, removed=(), make_files=True):
        units, layout, identities, members = [], [], {}, []
        for m in movies:
            uid = m["folder"] + "/" + m["video"]
            if make_files:
                folder = os.path.join(self.root, *m["folder"].split("/"))
                os.makedirs(folder, exist_ok=True)
                with open(os.path.join(folder, m["video"]), "wb") as fh:
                    fh.write(b"\0" * m["size"])
                for name in m["art"]:
                    with open(os.path.join(folder, name), "wb") as fh:
                        fh.write(b"old art")
            units.append({"id": uid, "folder_relpath": m["folder"], "container_relpath": None,
                          "videos": [{"relpath": uid, "name": m["video"], "size": m["size"],
                                      "mtime": 0, "kind": "video"}],
                          "artwork": [], "shared_folder": m["shared"],
                          "disc_structure": m["disc"]})
            identities[uid] = {"key": "x", "title": m["title"], "year": 1995,
                               "imdb_id": m["imdb"], "tmdb_id": m["tmdb"]}
            layout.append({"unit_id": uid, "title": m["title"], "year": 1995, "edition": None,
                           "collection": None, "current_folder": m["folder"],
                           "target_folder": m["target_folder"] or m["folder"],
                           "target_video_names": [m["target_video"] or m["video"]],
                           "changed": bool(m["target_folder"] or m["target_video"]),
                           "missing_art": m["missing"], "notes": []})
            if uid in removed:
                members.append({"unit_id": uid, "action": "remove", "reason": "repeat"})
        plan = {"root": self.root, "created_at": "2026-11-26T12:00:00-05:00",
                "settings": {"holding_dirname": "_Plex Fixer Holding"},
                "holding_dir": self.holding, "scan": {"root": self.root, "units": units},
                "identities": identities,
                "groups": [{"group_id": "g", "members": members, "status": "auto"}] if members
                else [],
                "layout": layout, "operations": [], "collections": {}, "needs_lookup": [],
                "summary": {}, "version": 1}
        with open(os.path.join(self.report, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        return plan

    def keys(self, tmdb=True, fanart=True):
        config = {}
        if tmdb:
            config["tmdb_api_key"] = TMDB_KEY
        if fanart:
            config["fanart_api_key"] = FANART_KEY
        with open(os.path.join(self.home, "config.local.json"), "w") as fh:
            json.dump(config, fh)

    # -- running ----------------------------------------------------------------
    def run_cli(self, *argv, http=None, json_mode=True):
        out, err = io.StringIO(), io.StringIO()
        args = list(argv) + (["--json-progress"] if json_mode else [])
        code = artwork.main(args, http_get=http if http is not None else FakeHttp(),
                            environ={"PLEXFIXER_HOME": self.home}, stdout=out, stderr=err)
        events = []
        if json_mode:
            for line in out.getvalue().splitlines():
                events.append(json.loads(line))       # stdout must be JSON lines only
        return code, events, err.getvalue(), out.getvalue()

    def fetch(self, *extra, http=None, json_mode=True):
        return self.run_cli("fetch", self.report, *extra, http=http, json_mode=json_mode)

    def done(self, events):
        dones = [e for e in events if e["event"] == "done"]
        self.assertEqual(len(dones), 1, events)
        return dones[0]

    def folder(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def listing(self, rel):
        return sorted(os.listdir(self.folder(rel)))

    def journal(self, run_dir):
        with open(os.path.join(run_dir, artwork.JOURNAL_NAME), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]


# ---------------------------------------------------------------------------
# pictures
# ---------------------------------------------------------------------------

class SniffTests(unittest.TestCase):
    def test_jpeg_and_png(self):
        ext, problem, dims = artwork.sniff_image(fake_jpeg())
        self.assertEqual((ext, problem, dims), (".jpg", "", (600, 900)))
        ext, problem, dims = artwork.sniff_image(fake_png())
        self.assertEqual((ext, problem, dims), (".png", "", (800, 310)))

    def test_refuses_non_pictures(self):
        html = b"<!DOCTYPE html><html>" + b"x" * 3000
        self.assertIn("web page", artwork.sniff_image(html)[1])
        webp = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 3000
        self.assertIn("WebP", artwork.sniff_image(webp)[1])
        self.assertIn("too small", artwork.sniff_image(fake_jpeg()[:500])[1])
        self.assertIn("not a JPEG or PNG", artwork.sniff_image(b"GIF89a" + b"\0" * 3000)[1])

    def test_refuses_cut_off_and_tiny_pictures(self):
        self.assertIn("cut off", artwork.sniff_image(fake_jpeg(size=5000)[:-2])[1])
        png = fake_png(size=4000)
        self.assertIn("cut off", artwork.sniff_image(png[:-200])[1])
        ext, problem, _ = artwork.sniff_image(fake_jpeg(width=1, height=1))
        self.assertIsNone(ext)
        self.assertIn("1x1", problem)

    def test_refuses_too_big(self):
        with mock.patch.object(artwork, "MAX_IMAGE_BYTES", 2000):
            self.assertIn("bigger", artwork.sniff_image(fake_jpeg(size=3000))[1])

    def test_metahub_urls(self):
        self.assertEqual(artwork.metahub_url("poster", "tt0113277"),
                         "https://images.metahub.space/poster/medium/tt0113277/img")
        self.assertEqual(artwork.metahub_url("fanart", "TT0113277"),
                         "https://images.metahub.space/background/medium/tt0113277/img")
        self.assertEqual(artwork.metahub_url("clearlogo", "tt0113277"),
                         "https://images.metahub.space/logo/medium/tt0113277/img")
        self.assertIsNone(artwork.metahub_url("poster", "12345"))
        self.assertIsNone(artwork.metahub_url("banner", "tt0113277"))


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pf-publish-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.tmp = os.path.join(self.dir, ".tmp.partial")
        self.final = os.path.join(self.dir, "poster.jpg")
        with open(self.tmp, "wb") as fh:
            fh.write(b"new")

    def check_never_replaces(self):
        with open(self.final, "wb") as fh:
            fh.write(b"theirs")
        with self.assertRaises(FileExistsError):
            artwork.publish_no_clobber(self.tmp, self.final)
        with open(self.final, "rb") as fh:
            self.assertEqual(fh.read(), b"theirs")
        self.assertTrue(os.path.exists(self.tmp))

    def test_default_path_never_replaces(self):
        self.check_never_replaces()

    def test_default_path_publishes(self):
        how = artwork.publish_no_clobber(self.tmp, self.final)
        self.assertIn(how, ("renamex", "link"))
        self.assertFalse(os.path.exists(self.tmp))
        with open(self.final, "rb") as fh:
            self.assertEqual(fh.read(), b"new")

    def test_hard_link_path(self):
        with mock.patch.object(artwork, "_renamex", None):
            self.check_never_replaces()
            os.remove(self.final)
            self.assertEqual(artwork.publish_no_clobber(self.tmp, self.final), "link")
        self.assertFalse(os.path.exists(self.tmp))

    def test_check_then_rename_path(self):
        def no_links(a, b):
            raise OSError(errno.ENOTSUP, "no hard links here")
        with mock.patch.object(artwork, "_renamex", None), mock.patch.object(os, "link", no_links):
            self.check_never_replaces()
            os.remove(self.final)
            self.assertEqual(artwork.publish_no_clobber(self.tmp, self.final), "rename")
        self.assertFalse(os.path.exists(self.tmp))


# ---------------------------------------------------------------------------
# fetch
# ---------------------------------------------------------------------------

class PreviewTests(LibraryCase):
    def test_preview_makes_no_requests_and_no_files(self):
        self.build([movie("Heat (1995)", missing=("poster", "fanart", "clearlogo", "banner")),
                    movie("Alien (1979)", imdb="tt0078748")])
        before = {d: self.listing(d) for d in ("Heat (1995)", "Alien (1979)")}
        http = FakeHttp(metahub_routes())
        code, events, _err, _out = self.fetch(http=http)
        self.assertEqual(code, 0)
        self.assertEqual(http.calls, [])
        self.assertFalse(os.path.exists(self.holding))
        self.assertEqual({d: self.listing(d) for d in before}, before)
        done = self.done(events)
        self.assertTrue(done["preview"])
        self.assertEqual(done["command"], "artwork-fetch")
        self.assertIsNone(done["run_dir"])
        dsts = sorted(i["dst"] for i in done["preview_items"])
        self.assertEqual(dsts, ["Alien (1979)/poster.jpg", "Heat (1995)/clearlogo.png",
                                "Heat (1995)/fanart.jpg", "Heat (1995)/poster.jpg"])
        for item in done["preview_items"]:
            self.assertEqual(set(item) >= {"src", "dst", "reason", "category", "size_bytes"},
                             True)
            self.assertEqual(item["category"], "artwork")
        self.assertIn("https://images.metahub.space/poster/medium/tt0113277/img",
                      [i["src"] for i in done["preview_items"]])
        self.assertEqual(events[0]["event"], "phase")
        self.assertEqual(events[0]["phase"], "artwork")

    def test_human_preview(self):
        self.build([movie("Heat (1995)")])
        code, _events, _err, out = self.fetch(json_mode=False)
        self.assertEqual(code, 0)
        self.assertIn("would add  Heat (1995)/poster.jpg", out)
        self.assertIn("preview", out)

    def test_human_run_and_undo(self):
        self.build([movie("Heat (1995)")])
        code, _events, _err, out = self.fetch("--yes", json_mode=False,
                                              http=FakeHttp(metahub_routes()))
        self.assertEqual(code, 0, out)
        self.assertIn("added poster.jpg", out)
        self.assertIn("plexfixer.artwork undo", out)
        run_dir = os.path.join(self.holding, os.listdir(self.holding)[0])
        code, _events, _err, out = self.run_cli("undo", run_dir, "--yes", json_mode=False)
        self.assertEqual(code, 0, out)
        self.assertIn("nothing was deleted", out)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv"])


class FetchTests(LibraryCase):
    def test_free_source_creates_the_files(self):
        self.build([movie("Heat (1995)", missing=("poster", "fanart", "clearlogo", "clearart"))])
        http = FakeHttp(metahub_routes())
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0, events)
        self.assertEqual(self.listing("Heat (1995)"),
                         ["Heat (1995).mkv", "clearlogo.png", "fanart.jpg", "poster.jpg"])
        with open(os.path.join(self.folder("Heat (1995)"), "poster.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), fake_jpeg(seed="tt0113277poster"))
        with open(os.path.join(self.folder("Heat (1995)"), "clearlogo.png"), "rb") as fh:
            self.assertEqual(fh.read(), fake_png(seed="tt0113277logo"))
        self.assertEqual(sorted(http.calls), sorted([
            "https://images.metahub.space/poster/medium/tt0113277/img",
            "https://images.metahub.space/background/medium/tt0113277/img",
            "https://images.metahub.space/logo/medium/tt0113277/img"]))
        done = self.done(events)
        self.assertFalse(done["preview"])
        self.assertEqual(done["summary"]["created"], 3)
        run_dir = done["run_dir"]
        self.assertTrue(os.path.basename(run_dir).endswith(" artwork"))
        self.assertEqual(os.path.dirname(run_dir), self.holding)
        self.assertEqual(done["journal"], os.path.join(run_dir, artwork.JOURNAL_NAME))
        self.assertTrue(os.path.isfile(done["result"]))
        lines = self.journal(run_dir)
        self.assertEqual(lines[0]["type"], "header")
        self.assertEqual(lines[0]["kind"], "artwork")
        self.assertEqual([l["type"] for l in lines[1:]], ["intent", "created"] * 3)
        for line in lines[1:]:
            self.assertEqual(line["folder"], "Heat (1995)")
            self.assertTrue(line["tmp"].startswith(artwork.TEMP_PREFIX))
        progress = [e for e in events if e["event"] == "progress"]
        self.assertEqual(progress[-1]["done"], 1)
        self.assertEqual(progress[-1]["total"], 1)

    def test_existing_art_under_another_name_is_respected(self):
        self.build([movie("Heat (1995)", missing=("poster", "fanart"),
                          art=["folder.jpg"]),
                    movie("Alien (1979)", imdb="tt0078748", missing=("poster",),
                          art=["Alien (1979).png"])])
        http = FakeHttp(metahub_routes())
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        self.assertEqual(http.calls, ["https://images.metahub.space/background/medium/tt0113277/img"])
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "fanart.jpg", "folder.jpg"])
        self.assertEqual(self.listing("Alien (1979)"), ["Alien (1979).mkv", "Alien (1979).png"])
        self.assertEqual(self.done(events)["summary"]["already_there"], 1)

    def test_a_web_page_is_not_saved(self):
        self.build([movie("Heat (1995)")])
        http = FakeHttp([("metahub", (200, b"<html>" + b"x" * 5000 + b"</html>"))])
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv"])
        summary = self.done(events)["summary"]
        self.assertEqual((summary["created"], summary["failed"]), (0, 1))
        self.assertIsNone(self.done(events)["run_dir"])     # nothing made, no run folder
        self.assertFalse(os.path.exists(self.holding))

    def test_art_that_appears_meanwhile_is_not_overwritten(self):
        self.build([movie("Heat (1995)")])
        folder = self.folder("Heat (1995)")

        def sneaky(url):
            with open(os.path.join(folder, "poster.jpg"), "wb") as fh:
                fh.write(b"the user's own poster")
            return 200, fake_jpeg()
        code, events, _err, _out = self.fetch("--yes", http=FakeHttp([("metahub", sneaky)]))
        self.assertEqual(code, 0)
        with open(os.path.join(folder, "poster.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"the user's own poster")
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "poster.jpg"])
        self.assertEqual(self.done(events)["summary"]["skipped_files"], 1)

    def test_name_taken_at_the_last_moment_parks_the_temp_file(self):
        self.build([movie("Heat (1995)")])
        folder = self.folder("Heat (1995)")
        real = artwork.publish_no_clobber

        def racing(tmp, final):
            with open(final, "wb") as fh:
                fh.write(b"raced in")
            return real(tmp, final)
        with mock.patch.object(artwork, "publish_no_clobber", racing):
            code, events, _err, _out = self.fetch("--yes", http=FakeHttp(metahub_routes()))
        self.assertEqual(code, 0)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "poster.jpg"])
        with open(os.path.join(folder, "poster.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"raced in")
        run_dir = self.done(events)["run_dir"]
        parked = os.path.join(run_dir, artwork.UNFINISHED_DIR, "Heat (1995)")
        self.assertEqual(len(os.listdir(parked)), 1)          # moved there, not deleted
        self.assertEqual([l["type"] for l in self.journal(run_dir)[1:]], ["intent", "abandoned"])

    def test_changed_or_missing_video_is_left_alone(self):
        self.build([movie("Heat (1995)"), movie("Alien (1979)", imdb="tt0078748")])
        with open(os.path.join(self.folder("Heat (1995)"), "Heat (1995).mkv"), "ab") as fh:
            fh.write(b"more")
        os.remove(os.path.join(self.folder("Alien (1979)"), "Alien (1979).mkv"))
        http = FakeHttp(metahub_routes())
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        self.assertEqual(http.calls, [])
        self.assertIsNone(self.done(events)["run_dir"])
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv"])
        code, events, _err, _out = self.fetch(http=http)
        skipped = {s["title"]: s["reason"] for s in self.done(events)["skipped"]}
        self.assertIn("changed size", skipped["Heat"])
        self.assertIn("not there", skipped["Alien"])

    def test_movies_that_must_not_get_art(self):
        self.build([movie("Shared (2001)", shared=True), movie("Disc (2002)", disc=True),
                    movie("Repeat (2003)"), movie("NoId (2004)", imdb=None),
                    movie("Loose.mkv", video="Loose.mkv")], removed=("Repeat (2003)/Repeat (2003).mkv",))
        # "Loose" sits in the library root in the plan
        with open(os.path.join(self.report, "plan.json")) as fh:
            plan = json.load(fh)
        for item in plan["layout"]:
            if item["title"] == "Loose.mkv":
                item["current_folder"] = item["target_folder"] = ""
        for unit in plan["scan"]["units"]:
            if unit["folder_relpath"] == "Loose.mkv":
                unit["folder_relpath"] = ""
        with open(os.path.join(self.report, "plan.json"), "w") as fh:
            json.dump(plan, fh)
        http = FakeHttp(metahub_routes())
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        self.assertEqual(http.calls, [])
        done = self.done(events)
        self.assertEqual(done["summary"]["skipped_movies"], 5)
        self.assertIsNone(done["run_dir"])

    def test_tidy_first_unless_before_tidy(self):
        self.build([movie("heat.1995.1080p", video="heat.mkv", target_folder="Heat (1995)",
                          target_video="Heat (1995).mkv")])
        http = FakeHttp(metahub_routes())
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        self.assertEqual(http.calls, [])
        self.assertIn("tidy-up", self.done(events)["skipped"][0]["reason"])
        self.assertEqual(self.listing("heat.1995.1080p"), ["heat.mkv"])
        code, events, _err, _out = self.fetch("--yes", "--before-tidy", http=http)
        self.assertEqual(code, 0)
        self.assertEqual(self.listing("heat.1995.1080p"), ["heat.mkv", "poster.jpg"])

    def test_already_tidied_movie_gets_art_in_its_new_folder(self):
        self.build([movie("heat.1995.1080p", video="heat.mkv", target_folder="Heat (1995)",
                          target_video="Heat (1995).mkv")])
        os.rename(self.folder("heat.1995.1080p"), self.folder("Heat (1995)"))
        os.rename(os.path.join(self.folder("Heat (1995)"), "heat.mkv"),
                  os.path.join(self.folder("Heat (1995)"), "Heat (1995).mkv"))
        code, events, _err, _out = self.fetch("--yes", http=FakeHttp(metahub_routes()))
        self.assertEqual(code, 0)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "poster.jpg"])

    def test_types_and_limit(self):
        self.build([movie("Heat (1995)", missing=("poster", "fanart", "clearlogo")),
                    movie("Alien (1979)", imdb="tt0078748", missing=("poster", "fanart"))])
        http = FakeHttp(metahub_routes())
        code, events, _err, _out = self.fetch("--yes", "--types", "fanart", "--limit", "1",
                                              http=http)
        self.assertEqual(code, 0)
        self.assertEqual(http.calls, ["https://images.metahub.space/background/medium/tt0113277/img"])
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "fanart.jpg"])
        self.assertEqual(self.listing("Alien (1979)"), ["Alien (1979).mkv"])
        self.assertEqual(self.done(events)["summary"]["movies"], 1)

    def test_bad_arguments_are_usage_errors(self):
        self.build([movie("Heat (1995)")])
        for extra in (["--types", "banner"], ["--limit", "0"], ["--bogus"]):
            code, events, err, _out = self.fetch(*extra)
            self.assertEqual(code, 2, extra)
            self.assertEqual(events[-1]["event"], "error")
            self.assertEqual(events[-1]["exit"], 2)
            self.assertTrue(err.strip())
        code, events, _err, _out = self.run_cli("fetch", os.path.join(self.base, "nope"))
        self.assertEqual((code, events[-1]["event"]), (2, "error"))
        self.assertIn("plan.json", events[-1]["message"])

    def test_drive_not_connected(self):
        self.build([movie("Heat (1995)")])
        shutil.rmtree(self.root)
        code, events, _err, _out = self.fetch("--yes")
        self.assertEqual(code, 2)
        self.assertIn("drive", events[-1]["message"])

    def test_stops_after_20_network_failures_in_a_row(self):
        self.build([movie("M{:02d} (2000)".format(n), imdb="tt{:07d}".format(n + 1))
                    for n in range(25)])
        http = FakeHttp([("metahub", online.OnlineError("Could not reach metahub: down."))])
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 1)
        summary = self.done(events)["summary"]
        self.assertTrue(summary["stopped"])
        self.assertEqual(summary["failed"], artwork.MAX_FAILS_IN_A_ROW)
        self.assertEqual(len(http.calls), artwork.MAX_FAILS_IN_A_ROW * artwork.MAX_TRIES)

    def test_pictures_that_do_not_exist_are_not_failures(self):
        self.build([movie("M{:02d} (2000)".format(n), imdb="tt{:07d}".format(n + 1))
                    for n in range(25)])
        http = FakeHttp([("metahub", (404, b""))])
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        summary = self.done(events)["summary"]
        self.assertEqual((summary["not_found"], summary["failed"], summary["stopped"]),
                         (25, 0, False))
        self.assertEqual(len(http.calls), 25)

    def test_server_trouble_is_retried(self):
        self.build([movie("Heat (1995)")])
        answers = [(503, b""), (200, fake_jpeg())]
        http = FakeHttp([("metahub", lambda url: answers.pop(0))])
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        self.assertEqual(len(http.calls), 2)
        self.assertIn("poster.jpg", self.listing("Heat (1995)"))

    def test_the_same_picture_for_two_movies_is_a_stand_in(self):
        self.build([movie("Heat (1995)"), movie("Alien (1979)", imdb="tt0078748")])
        http = FakeHttp([("metahub", (200, fake_jpeg(seed="placeholder")))])
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0)
        summary = self.done(events)["summary"]
        self.assertEqual((summary["created"], summary["not_found"]), (1, 1))
        self.assertTrue(any(e["event"] == "log" and e["level"] == "warning" for e in events))

    def test_keys_use_tmdb_and_fanart(self):
        self.keys()
        self.build([movie("Heat (1995)", tmdb=949, missing=("poster", "fanart", "clearlogo"))])
        details = {"id": 949, "title": "Heat", "poster_path": "/p.jpg", "images": {
            "posters": [{"file_path": "/poster-en.jpg", "iso_639_1": "en", "vote_average": 5}],
            "backdrops": [{"file_path": "/back.jpg", "iso_639_1": None, "vote_average": 5}],
            "logos": []}}
        fan = {"hdmovielogo": [{"id": "1", "url": "https://assets.fanart.tv/logo.png",
                                "lang": "en", "likes": "3"}]}
        http = FakeHttp([
            ("api.themoviedb.org/3/movie/949", (200, json.dumps(details).encode())),
            ("webservice.fanart.tv/v3/movies/949", (200, json.dumps(fan).encode())),
            ("image.tmdb.org/t/p/original/poster-en.jpg", (200, fake_jpeg(seed="p"))),
            ("image.tmdb.org/t/p/original/back.jpg", (200, fake_jpeg(seed="b", width=1920,
                                                                     height=1080))),
            ("assets.fanart.tv/logo.png", (200, fake_png(seed="l"))),
        ])
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0, events)
        self.assertEqual(self.listing("Heat (1995)"),
                         ["Heat (1995).mkv", "clearlogo.png", "fanart.jpg", "poster.jpg"])
        self.assertFalse(any("metahub" in u for u in http.calls))
        run_dir = self.done(events)["run_dir"]
        with open(os.path.join(run_dir, artwork.JOURNAL_NAME), encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn(TMDB_KEY, text)
        self.assertNotIn(FANART_KEY, text)
        sources = {l["art_type"]: l["source"] for l in self.journal(run_dir) if l.get("type") == "created"}
        self.assertEqual(sources, {"poster": "TMDB", "fanart": "TMDB", "clearlogo": "fanart.tv"})

    def test_keys_mode_falls_back_to_the_free_service(self):
        self.keys(fanart=False)
        self.build([movie("Heat (1995)", tmdb=None, missing=("poster", "clearlogo"))])
        details = {"id": 949, "title": "Heat", "images": {
            "posters": [{"file_path": "/poster-en.jpg", "iso_639_1": "en"}], "logos": []}}
        http = FakeHttp([
            ("api.themoviedb.org/3/find/tt0113277", (200, json.dumps(
                {"movie_results": [{"id": 949}]}).encode())),
            ("api.themoviedb.org/3/movie/949", (200, json.dumps(details).encode())),
            ("image.tmdb.org/t/p/original/poster-en.jpg", (404, b"")),
        ] + metahub_routes())
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0, events)
        self.assertEqual(self.listing("Heat (1995)"),
                         ["Heat (1995).mkv", "clearlogo.png", "poster.jpg"])
        run_dir = self.done(events)["run_dir"]
        sources = {l["art_type"]: l["source"] for l in self.journal(run_dir) if l.get("type") == "created"}
        self.assertEqual(sources, {"poster": "metahub", "clearlogo": "metahub"})

    def test_source_tmdb_without_keys_is_a_usage_error(self):
        self.build([movie("Heat (1995)")])
        code, events, _err, _out = self.fetch("--source", "tmdb")
        self.assertEqual(code, 2)
        self.assertIn("TMDB", events[-1]["message"])

    def test_rejected_key_turns_tmdb_off_and_uses_the_free_service(self):
        self.keys(fanart=False)
        self.build([movie("Heat (1995)", tmdb=949), movie("Alien (1979)", imdb="tt0078748",
                                                          tmdb=348)])
        http = FakeHttp([("api.themoviedb.org", (401, b"{}"))] + metahub_routes())
        code, events, _err, _out = self.fetch("--yes", http=http)
        self.assertEqual(code, 0, events)
        self.assertEqual(sum("api.themoviedb.org" in u for u in http.calls), 1)
        self.assertIn("poster.jpg", self.listing("Alien (1979)"))
        self.assertTrue(any(e["event"] == "log" and e["level"] == "error" and "TMDB" in e["message"]
                            for e in events))

    def test_fixture_plan_shape_is_understood(self):
        with open(os.path.join(FIXTURES, "plan_template.json"), encoding="utf-8") as fh:
            text = fh.read()
        text = text.replace('"ROOT"', json.dumps(self.root)).replace('"HOLDING"',
                                                                     json.dumps(self.holding))
        plan = json.loads(text)
        for unit in plan["scan"]["units"]:
            folder = os.path.join(self.root, unit["folder_relpath"])
            os.makedirs(folder)
            for v in unit["videos"]:
                with open(os.path.join(folder, v["name"]), "wb") as fh:
                    fh.write(b"\0" * v["size"])
        with open(os.path.join(self.report, "plan.json"), "w") as fh:
            json.dump(plan, fh)
        code, events, _err, _out = self.fetch()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.done(events)["preview_items"]), 4)   # 3 for Heat, 1 for Alien


# ---------------------------------------------------------------------------
# undo
# ---------------------------------------------------------------------------

class UndoTests(LibraryCase):
    def fetched(self, **kw):
        self.build([movie("Heat (1995)", missing=("poster", "fanart"), **kw)])
        code, events, _err, _out = self.fetch("--yes", http=FakeHttp(metahub_routes()))
        self.assertEqual(code, 0, events)
        return self.done(events)["run_dir"]

    def test_undo_preview_then_undo_twice(self):
        run_dir = self.fetched()
        code, events, _err, _out = self.run_cli("undo", run_dir)
        self.assertEqual(code, 0)
        done = self.done(events)
        self.assertTrue(done["preview"])
        self.assertEqual(done["command"], "artwork-undo")
        self.assertEqual(sorted(i["src"] for i in done["preview_items"]),
                         ["Heat (1995)/fanart.jpg", "Heat (1995)/poster.jpg"])
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "fanart.jpg", "poster.jpg"])

        code, events, _err, _out = self.run_cli("undo", run_dir, "--yes")
        self.assertEqual(code, 0, events)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv"])
        taken = os.path.join(run_dir, artwork.TAKEN_OUT_DIR, "Heat (1995)")
        self.assertEqual(sorted(os.listdir(taken)), ["fanart.jpg", "poster.jpg"])
        self.assertEqual(self.done(events)["summary"]["moved"], 2)

        # The user adds their own poster afterwards; undo again must not touch it.
        with open(os.path.join(self.folder("Heat (1995)"), "poster.jpg"), "wb") as fh:
            fh.write(fake_jpeg(seed="tt0113277poster"))      # even the very same bytes
        code, events, _err, _out = self.run_cli("undo", run_dir, "--yes")
        self.assertEqual(code, 0)
        self.assertEqual(self.done(events)["summary"]["moved"], 0)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "poster.jpg"])
        self.assertEqual(sorted(os.listdir(taken)), ["fanart.jpg", "poster.jpg"])

    def test_undo_leaves_a_changed_file(self):
        run_dir = self.fetched()
        with open(os.path.join(self.folder("Heat (1995)"), "poster.jpg"), "ab") as fh:
            fh.write(b"edited")
        code, events, _err, _out = self.run_cli("undo", run_dir, "--yes")
        self.assertEqual(code, 0)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv", "poster.jpg"])
        self.assertEqual(self.done(events)["summary"]["left_alone"], 1)

    def test_crash_after_the_intent_line_undo_parks_the_temp_file(self):
        self.build([movie("Heat (1995)")])

        def crash(tmp, final):
            raise KeyboardInterrupt
        with mock.patch.object(artwork, "publish_no_clobber", crash):
            code, events, _err, _out = self.fetch("--yes", http=FakeHttp(metahub_routes()))
        self.assertEqual(code, 130)
        leftovers = [n for n in self.listing("Heat (1995)") if n.startswith(artwork.TEMP_PREFIX)]
        self.assertEqual(len(leftovers), 1)
        run_dirs = os.listdir(self.holding)
        self.assertEqual(len(run_dirs), 1)
        run_dir = os.path.join(self.holding, run_dirs[0])
        self.assertEqual([l["type"] for l in self.journal(run_dir)], ["header", "intent"])
        code, events, _err, _out = self.run_cli("undo", run_dir, "--yes")
        self.assertEqual(code, 0, events)
        self.assertEqual(self.listing("Heat (1995)"), ["Heat (1995).mkv"])
        self.assertEqual(os.listdir(os.path.join(run_dir, artwork.TAKEN_OUT_DIR, "Heat (1995)")),
                         leftovers)

    def test_undo_of_something_else_is_refused(self):
        os.makedirs(os.path.join(self.base, "run"))
        with open(os.path.join(self.base, "run", artwork.JOURNAL_NAME), "w") as fh:
            fh.write(json.dumps({"type": "header", "kind": "cleanup"}) + "\n")
        code, events, _err, _out = self.run_cli("undo", os.path.join(self.base, "run"))
        self.assertEqual(code, 2)
        code, events, _err, _out = self.run_cli("undo", os.path.join(self.base, "nothing"))
        self.assertEqual(code, 2)
        self.assertEqual(events[-1]["command"], "artwork-undo")


class CommandLineTests(LibraryCase):
    def test_module_runs_as_a_command(self):
        self.build([movie("Heat (1995)")])
        env = dict(os.environ, PLEXFIXER_HOME=self.home, PYTHONDONTWRITEBYTECODE="1",
                   PYTHONPATH=PROJECT)
        for name in ("PLEXFIXER_TMDB_KEY", "PLEXFIXER_TMDB_TOKEN", "PLEXFIXER_FANART_KEY"):
            env.pop(name, None)
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.artwork", "fetch",
                               self.report, "--json-progress"], cwd=PROJECT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(events[-1]["event"], "done")
        self.assertTrue(events[-1]["preview"])
        self.assertEqual(events[-1]["preview_items"][0]["dst"], "Heat (1995)/poster.jpg")


if __name__ == "__main__":
    unittest.main()
