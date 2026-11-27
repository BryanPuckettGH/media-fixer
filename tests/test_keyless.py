"""Tests for plexfixer.keyless. No network: real responses saved on 2026-11-26 in
tests/fixtures/keyless/ (images and summaries trimmed) are served by a fake http_get."""
import io
import json
import os
import re
import shutil
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from plexfixer import identify, keyless, names
from plexfixer.models import ParsedName

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures", "keyless")


def fixture(name):
    with open(os.path.join(FX, name), "rb") as fh:
        return fh.read()


IMDB = {
    "harry%20potter%20and%20the%20chamber%20of%20secrets": "imdb_hp2.json",
    "top%20gun%20maverick": "imdb_topgun.json",
    "12%20angry%20men": "imdb_12angry.json",
    "pixels": "imdb_pixels.json",
    "2018%20tomb%20raider": "imdb_2018tombraider.json",
    "tomb%20raider": "imdb_tombraider.json",
}


class FakeWeb:
    """Answers like the real services from the saved fixtures; records every URL."""

    def __init__(self, overrides=None):
        self.calls = []
        self.overrides = list(overrides or [])   # (needle, answer or callable)

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        for needle, answer in self.overrides:
            if needle in url:
                if isinstance(answer, BaseException):
                    raise answer
                return answer(url) if callable(answer) else answer
        if url.startswith("https://v3.sg.media-imdb.com/suggestion/x/"):
            query = url[len("https://v3.sg.media-imdb.com/suggestion/x/"):-len(".json")]
            name = IMDB.get(query)
            return (200, fixture(name)) if name else (200, fixture("imdb_nothing.json"))
        if url.startswith("https://v3-cinemeta.strem.io/meta/movie/"):
            imdb = url.rsplit("/", 1)[-1][:-len(".json")]
            path = os.path.join(FX, "cine_meta_%s.json" % imdb)
            return (200, fixture(os.path.basename(path))) if os.path.exists(path) else (404, b"")
        if url.startswith("https://v3-cinemeta.strem.io/catalog/movie/top/search="):
            if "tomb%20raider" in url:
                return 200, fixture("cine_search_tombraider.json")
            if "harry%20potter" in url:
                return 200, fixture("cine_search_hp2.json")
            return 200, b'{"metas": []}'
        if url.startswith("https://query.wikidata.org/sparql?"):
            imdb = re.search(r"tt\d+", urllib.parse.unquote(url)).group(0)
            path = os.path.join(FX, "wikidata_%s.json" % imdb)
            if os.path.exists(path):
                return 200, fixture(os.path.basename(path))
            return 200, b'{"head": {"vars": []}, "results": {"bindings": []}}'
        if url.startswith("https://api.tvmaze.com/"):
            if "search/shows?q=the%20office" in url:
                return 200, fixture("tvm_search_office.json")
            if "search/shows?q=breaking%20bad" in url:
                return 200, fixture("tvm_search_bb.json")
            if "shows/169/episodes?specials=1" in url:
                return 200, fixture("tvm_eps_169.json")
            if "lookup/shows?thetvdb=81189" in url or url.endswith("/shows/169"):
                return 200, json.dumps(json.loads(fixture("tvm_single_bb.json"))).encode()
            return 200, b"[]"
        raise AssertionError("unexpected URL: " + url)

    def urls(self):
        return [u for u, _ in self.calls]


def lookup(web=None, **kw):
    kw.setdefault("min_interval", 0)
    return keyless.KeylessLookup(http_get=web or FakeWeb(), **kw)


def parsed(name):
    return names.parse_name(name)


def run_with_fake_clock(calls):
    """Run calls with a fake monotonic clock that only moves when the code sleeps.

    Returns the list of waits, so the spacing between requests can be checked exactly.
    """
    clock = [1000.0]
    waits = []

    def fake_sleep(seconds):
        waits.append(round(seconds, 6))
        clock[0] += seconds
    with mock.patch.object(keyless.time, "monotonic", lambda: clock[0]), \
            mock.patch.object(keyless, "_sleep", fake_sleep):
        for call in calls:
            call()
    return waits


class MovieTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(keyless, "_sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_harry_potter_full_answer(self):
        web = FakeWeb()
        got = lookup(web).identify(parsed("Harry.Potter.and.the.Chamber.of.Secrets.2002.1080p"
                                          ".BluRay.x264-YIFY"), 161 * 60)
        self.assertEqual(got, {"tmdb_id": 672, "imdb_id": "tt0295297",
                               "title": "Harry Potter and the Chamber of Secrets", "year": 2002,
                               "collection": "Harry Potter", "collection_id": 1241,
                               "confidence": "high"})
        hosts = [urllib.parse.urlsplit(u).netloc for u in web.urls()]
        self.assertEqual(hosts, ["v3.sg.media-imdb.com", "v3-cinemeta.strem.io",
                                 "query.wikidata.org"])
        for _, headers in web.calls:
            self.assertEqual(headers["User-Agent"], "PlexFixer/2.0 (+https://github.com/)")

    def test_video_game_and_audiobook_never_win(self):
        got = lookup().identify(ParsedName(raw="x", title="Harry Potter and the Chamber of "
                                           "Secrets", norm_title="", year=2002))
        self.assertEqual(got["imdb_id"], "tt0295297")          # not tt0304140 (video game)

    def test_top_gun_collection_from_title_overlap(self):
        got = lookup().identify(parsed("Top Gun Maverick (2022) [2160p] [4K]"))
        self.assertEqual((got["imdb_id"], got["tmdb_id"], got["title"], got["confidence"]),
                         ("tt1745960", 361743, "Top Gun: Maverick", "high"))
        self.assertEqual((got["collection"], got["collection_id"]), ("Top Gun", None))

    def test_12_angry_men_feature_not_tv_movie(self):
        got = lookup().identify(parsed("12.Angry.Men.1957.REMASTERED.720p"))
        self.assertEqual((got["imdb_id"], got["year"], got["confidence"], got["collection"]),
                         ("tt0050083", 1957, "high", None))

    def test_pixels_feature_not_series_or_short(self):
        got = lookup().identify(parsed("Pixels 2015 HDRip XviD"))
        self.assertEqual((got["imdb_id"], got["tmdb_id"], got["confidence"]),
                         ("tt2120120", 257344, "high"))

    def test_leading_year_is_read_as_the_year(self):
        got = lookup().identify(parsed("2018 Tomb Raider 1080p"))
        self.assertEqual((got["imdb_id"], got["title"], got["year"], got["confidence"]),
                         ("tt1365519", "Tomb Raider", 2018, "high"))

    def test_without_year_at_most_medium_and_no_wikidata_call(self):
        web = FakeWeb()
        got = lookup(web).identify(parsed("Tomb Raider"))
        self.assertEqual(got["imdb_id"], "tt1365519")
        self.assertEqual(got["confidence"], "medium")
        self.assertFalse(any("wikidata" in u for u in web.urls()))

    def test_runtime_mismatch_makes_it_low(self):
        got = lookup().identify(parsed("Pixels 2015"), 20 * 60)        # a 20-minute file
        self.assertEqual(got["confidence"], "low")
        got = lookup().identify(parsed("Pixels 2015"), 106 * 60 + 30)
        self.assertEqual(got["confidence"], "high")

    def test_nothing_found(self):
        self.assertIsNone(lookup().identify(parsed("Zzqxv Nonexistent Blorft 1999")))
        self.assertIsNone(lookup(FakeWeb()).identify(None))
        self.assertIsNone(lookup().identify(ParsedName(raw="", title="  ", norm_title="")))

    def test_cinemeta_search_is_the_backup_when_imdb_is_down(self):
        web = FakeWeb([("v3.sg.media-imdb.com", (503, b""))])
        lk = lookup(web)
        got = lk.identify(parsed("Tomb Raider (2018)"))
        self.assertEqual((got["imdb_id"], got["confidence"]), ("tt1365519", "high"))
        self.assertEqual(sum("media-imdb" in u for u in web.urls()), 3)    # 3 tries
        self.assertTrue(any("HTTP 503" in e for e in lk.errors))
        self.assertIsNone(lk.disabled_reason)

    def test_never_raises_and_stops_after_repeated_failures(self):
        boom = keyless._online.OnlineError("Could not reach host: no internet.")
        web = FakeWeb([("https://", boom)])
        lk = lookup(web, max_failures=2)
        for _ in range(4):
            self.assertIsNone(lk.identify(parsed("Pixels 2015")))
        self.assertIsNotNone(lk.disabled_reason)
        self.assertIn("lookup stopped", lk.disabled_reason)
        self.assertTrue(lk.errors)
        self.assertEqual(len(lk.errors), len(set(lk.errors)))
        before = len(web.calls)
        self.assertIsNone(lk.identify(parsed("Pixels 2015")))
        self.assertEqual(len(web.calls), before)                         # no more requests
        self.assertIsNone(lk.fanart_disabled_reason)

    def test_unexpected_bug_is_recorded_not_raised(self):
        web = FakeWeb([("media-imdb", lambda url: (200, b'{"d": "not a list"}')),
                       ("cinemeta", lambda url: (200, b'{"metas": [42, {"type": "movie"}]}'))])
        lk = lookup(web)
        self.assertIsNone(lk.identify(parsed("Pixels 2015")))
        with mock.patch.object(keyless.KeylessLookup, "_identify", side_effect=KeyError("x")):
            self.assertIsNone(lk.identify(parsed("Pixels 2015")))
        self.assertTrue(any("unexpected problem" in e for e in lk.errors))

    def test_wikidata_trouble_still_returns_the_movie(self):
        web = FakeWeb([("query.wikidata.org", (500, b""))])
        lk = lookup(web)
        got = lk.identify(parsed("Harry Potter and the Chamber of Secrets (2002)"))
        self.assertEqual((got["imdb_id"], got["tmdb_id"], got["collection"]),
                         ("tt0295297", 672, None))
        self.assertTrue(any("Wikidata" in e for e in lk.errors))

    def test_retry_429_then_success(self):
        answers = [(429, b""), (200, fixture("imdb_pixels.json"))]
        web = FakeWeb([("media-imdb", lambda url: answers.pop(0))])
        with mock.patch.object(keyless, "_sleep") as slept:
            got = lookup(web).identify(parsed("Pixels 2015"))
        self.assertEqual(got["imdb_id"], "tt2120120")
        self.assertIn(mock.call(1.0), slept.call_args_list)

    def test_identify_imdb(self):
        got = lookup().identify_imdb("TT0295297")
        self.assertEqual((got["title"], got["year"], got["tmdb_id"], got["collection"],
                          got["confidence"]),
                         ("Harry Potter and the Chamber of Secrets", 2002, 672, "Harry Potter",
                          "high"))
        self.assertIsNone(lookup().identify_imdb("nonsense"))

    def test_works_with_identify_units_contract(self):
        """identify._apply_online accepts the answer (high -> used, capped at medium)."""
        ident = identify.Identity(key="name:x", title="Pixels", year=2015, source="name",
                                  confidence="low") if hasattr(identify, "Identity") else None
        if ident is None:
            from plexfixer.models import Identity
            ident = Identity(key="name:x", title="Pixels", year=2015, source="name",
                             confidence="low")
        identify._apply_online(ident, lookup().identify(parsed("Harry Potter and the Chamber "
                                                               "of Secrets 2002")))
        self.assertEqual((ident.key, ident.source, ident.collection, ident.collection_id),
                         ("imdb:tt0295297", "online", "Harry Potter", 1241))


class CollectionTests(unittest.TestCase):
    def series(self, name):
        return keyless.parse_wikidata(json.loads(fixture(name)))

    def test_clean_series_name(self):
        for raw, want in [("Harry Potter film series", "Harry Potter"),
                          ("The Dark Knight Trilogy", "The Dark Knight"),
                          ("Star Wars original trilogy", "Star Wars"),
                          ("Alien (film series)", "Alien"),
                          ("Despicable Me franchise", "Despicable Me"),
                          ("The Twilight Saga", "The Twilight Saga"),
                          ("Kung Fu Panda", "Kung Fu Panda"),
                          ("Series", "Series")]:
            self.assertEqual(keyless.clean_series_name(raw), want, raw)

    def test_pick_collection_real_wikidata_answers(self):
        cases = [("wikidata_tt0371746.json", "Iron Man", ("Iron Man", 131292)),
                 ("wikidata_tt0120737.json", "The Lord of the Rings: The Fellowship of the Ring",
                  ("The Lord of the Rings", 119)),
                 ("wikidata_tt0076759.json", "Star Wars", ("Star Wars", 10)),
                 ("wikidata_tt0441773.json", "Kung Fu Panda", ("Kung Fu Panda", 77816)),
                 ("wikidata_tt1745960.json", "Top Gun: Maverick", ("Top Gun", None)),
                 ("wikidata_tt1365519.json", "Tomb Raider", (None, None))]
        for name, title, want in cases:
            facts = self.series(name)
            self.assertEqual(keyless.pick_collection(title, facts["series"]), want, name)

    def test_shared_universe_is_not_a_collection(self):
        series = [{"label": "Marvel Cinematic Universe", "types": {"Q196600"},
                   "tmdb_collection": None},
                  {"label": "Marvel Cinematic Universe Phase One", "types": {"Q24856"},
                   "tmdb_collection": None}]
        self.assertEqual(keyless.pick_collection("The Incredible Hulk", series), (None, None))

    def test_parse_wikidata_tmdb_id(self):
        self.assertEqual(self.series("wikidata_tt0050083.json"), {"tmdb_id": 389, "series": []})
        self.assertEqual(keyless.parse_wikidata(None), {"tmdb_id": None, "series": []})


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="keyless-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_disk_cache_reused_and_atomic(self):
        web = FakeWeb()
        first = lookup(web, cache_dir=self.tmp).identify(parsed("Pixels 2015"))
        sent = len(web.calls)
        again_web = FakeWeb([("https://", AssertionError("should come from the cache"))])
        second = lookup(again_web, cache_dir=self.tmp).identify(parsed("Pixels 2015"))
        self.assertEqual(first, second)
        self.assertEqual(again_web.calls, [])
        files = os.listdir(os.path.join(self.tmp, "keyless"))
        self.assertEqual(len(files), sent)
        self.assertFalse([f for f in files if f.startswith(".tmp-")])
        with open(os.path.join(self.tmp, "keyless", files[0]), encoding="utf-8") as fh:
            entry = json.load(fh)
        self.assertEqual(sorted(entry), ["data", "fetched_at", "status", "url"])

    def test_404_is_cached_as_none(self):
        http = keyless._Http(lambda u, h: (404, b""), self.tmp, "keyless", 0, 30)
        self.assertIsNone(http.get_json("https://example.test/x", "Test"))
        http2 = keyless._Http(lambda u, h: (500, b""), self.tmp, "keyless", 0, 30)
        self.assertIsNone(http2.get_json("https://example.test/x", "Test"))

    def test_bad_json_and_403_raise_keyless_error(self):
        http = keyless._Http(lambda u, h: (200, b"<html>"), None, "keyless", 0, None)
        with self.assertRaises(keyless.KeylessError):
            http.get_json("https://example.test/a", "Test")
        http = keyless._Http(lambda u, h: (403, b""), None, "keyless", 0, None)
        with self.assertRaises(keyless._online.OnlineError):
            http.get_json("https://example.test/b", "Test")

    def test_default_transport_closes_http_errors(self):
        err = urllib.error.HTTPError("https://x.test/a", 429, "Too Many Requests", {},
                                     io.BytesIO(b"slow down"))
        with mock.patch.object(keyless.urllib.request, "urlopen", side_effect=err):
            self.assertEqual(keyless._default_get("https://x.test/a", {}), (429, b"slow down"))
        self.assertTrue(err.fp.closed)
        with mock.patch.object(keyless.urllib.request, "urlopen",
                               side_effect=urllib.error.URLError("nodename not known")):
            with self.assertRaises(keyless.KeylessError) as caught:
                keyless._default_get("https://x.test/b", {})
        self.assertIn("Could not reach x.test", str(caught.exception))

    def test_min_interval_per_host(self):
        slept = []
        clock = [100.0]
        http = keyless._Http(lambda u, h: (200, b"{}"), None, "keyless", 0.2, None)
        with mock.patch.object(keyless.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(keyless, "_sleep", slept.append):
            http.get_json("https://a.test/1", "A")
            http.get_json("https://b.test/1", "B")      # other host: no wait
            http.get_json("https://a.test/2", "A")      # same host: waits
        self.assertEqual(len(slept), 1)
        self.assertAlmostEqual(slept[0], 0.2)


class TvMazeTests(unittest.TestCase):
    def tv(self, web=None):
        return keyless.TvMaze(http_get=web or FakeWeb(), min_interval=0)

    def test_breaking_bad(self):
        got = self.tv().search_show("Breaking Bad")
        self.assertEqual(got["id"], 169)
        self.assertEqual((got["name"], got["year"], got["tvdb_id"], got["imdb_id"]),
                         ("Breaking Bad", 2008, 81189, "tt0903747"))
        self.assertEqual(got["confidence"], "high")

    def test_the_office_by_year_and_country(self):
        tv = self.tv()
        self.assertEqual(tv.search_show("The Office", 2005)["id"], 526)
        self.assertEqual(tv.search_show("The Office", 2001)["id"], 1292)
        self.assertEqual(tv.search_show("The Office (2001)")["id"], 1292)
        self.assertEqual(tv.search_show("The Office (US)")["id"], 526)
        self.assertEqual(tv.search_show("The Office (UK)")["tvdb_id"], 78107)
        self.assertEqual(tv.search_show("The Office")["confidence"], "low")   # ambiguous

    def test_id_tag_uses_lookup(self):
        web = FakeWeb()
        got = self.tv(web).search_show("Breaking Bad {tvdb-81189}")
        self.assertEqual(got["id"], 169)
        self.assertTrue(any("lookup/shows?thetvdb=81189" in u for u in web.urls()))

    def test_split_show_name(self):
        self.assertEqual(keyless.split_show_name("Doctor Who (2005) [imdb-tt0436992]"),
                         ("Doctor Who", 2005, None, {"imdb": "tt0436992"}))
        self.assertEqual(keyless.split_show_name("Shameless US")[:3], ("Shameless", None, "US"))
        self.assertEqual(keyless.split_show_name("1923")[:2], ("1923", None))

    def test_episodes_and_titles(self):
        tv = self.tv()
        eps = tv.episodes(169)
        self.assertEqual(len(eps), 63)
        self.assertEqual(eps[0], {"season": 1, "number": 1, "name": "Pilot",
                                  "airdate": "2008-01-20", "type": "regular"})
        special = [e for e in eps if e["number"] is None]
        self.assertEqual(special[0]["type"], "significant_special")
        titles = tv.episode_titles(169)
        self.assertEqual(len(titles), 62)
        self.assertEqual(titles[(1, 1)], "Pilot")
        self.assertEqual(titles[(5, 16)], "Felina")

    def test_never_raises(self):
        boom = keyless._online.OnlineError("Could not reach api.tvmaze.com: offline.")
        tv = keyless.TvMaze(http_get=FakeWeb([("tvmaze", boom)]), min_interval=0, max_failures=2)
        with mock.patch.object(keyless, "_sleep", lambda s: None):
            self.assertIsNone(tv.search_show("Breaking Bad"))
            self.assertEqual(tv.episodes(169), [])
            self.assertEqual(tv.episode_titles(169), {})
        self.assertTrue(tv.errors)
        self.assertIsNotNone(tv.disabled_reason)
        self.assertEqual(tv.episodes("abc"), [])

    def test_default_spacing_is_half_a_second(self):
        """TVmaze allows 20 calls per 10 s per IP address: requests are >= 0.5 s apart."""
        web = FakeWeb()
        tv = keyless.TvMaze(http_get=web)                     # default min_interval
        waits = run_with_fake_clock([lambda: tv.search_show("Breaking Bad"),
                                     lambda: tv.episodes(169),
                                     lambda: tv.lookup_show(tvdb_id=81189)])
        self.assertEqual(len(web.calls), 3)
        self.assertEqual(waits, [0.5, 0.5])
        self.assertEqual(keyless.TVMAZE_MIN_INTERVAL_S, 0.5)

    def test_tvmaze_floor_beats_a_faster_setting(self):
        tv = keyless.TvMaze(http_get=FakeWeb(), min_interval=0.2)
        waits = run_with_fake_clock([lambda: tv.episodes(169), lambda: tv.episodes(169)])
        self.assertEqual(waits, [0.5])

    def test_movie_hosts_keep_0_2_s(self):
        lk = keyless.KeylessLookup(http_get=FakeWeb())        # default min_interval
        url = "https://v3.sg.media-imdb.com/suggestion/x/pixels.json"
        waits = run_with_fake_clock([lambda: lk.http.get_json(url, "IMDb search"),
                                     lambda: lk.http.get_json(url, "IMDb search")])
        self.assertEqual(waits, [0.2])

    def test_429_backoff_then_success(self):
        answers = [(429, b""), (429, b""), (200, fixture("tvm_search_bb.json"))]
        web = FakeWeb([("search/shows", lambda url: answers.pop(0))])
        tv = keyless.TvMaze(http_get=web)
        found = []
        waits = run_with_fake_clock([lambda: found.append(tv.search_show("Breaking Bad"))])
        self.assertEqual(found[0]["id"], 169)
        self.assertEqual(len(web.calls), 3)
        self.assertEqual(waits, [1.0, 2.0])                   # back-off, then the 0.5 s is used up
        self.assertEqual(tv.errors, [])

    def test_429_three_times_is_a_readable_error(self):
        web = FakeWeb([("tvmaze", (429, b""))])
        tv = keyless.TvMaze(http_get=web)
        found = []
        run_with_fake_clock([lambda: found.append(tv.search_show("Breaking Bad"))])
        self.assertEqual(found, [None])
        self.assertEqual(len(web.calls), 3)
        self.assertTrue(any("too busy" in e and "TVmaze" in e for e in tv.errors))


if __name__ == "__main__":
    unittest.main()
