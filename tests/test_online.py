"""Tests for plexfixer.online. No real network: every client gets a fake http_get."""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from plexfixer import online
from plexfixer.models import ART_TYPES, ParsedName

HERE = os.path.dirname(os.path.abspath(__file__))
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")

V3_KEY = "0123456789abcdef0123456789abcdef"
V4_TOKEN = "eyJhbGciOiJIUzI1NiJ9." + "a" * 80 + ".signature_part"
FANART_KEY = "fedcba9876543210fedcba9876543210"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def jb(obj):
    """JSON bytes."""
    return json.dumps(obj).encode("utf-8")


class FakeHttp:
    """Records every call. Answers from a queue first, then from routes (substring match).

    A route value may be a (status, body) tuple or a function url -> (status, body).
    Any URL nobody expected fails the test loudly.
    """

    def __init__(self, routes=None, queue=None):
        self.routes = list(routes or [])
        self.queue = list(queue or [])
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        if self.queue:
            answer = self.queue.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        for needle, answer in self.routes:
            if needle in url:
                return answer(url) if callable(answer) else answer
        raise AssertionError("unexpected URL: " + url)

    def urls(self):
        return [u for u, _ in self.calls]


def never_called(url, headers):
    raise AssertionError("no HTTP request expected, got " + url)


def qs(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True)


def pn(title, year=None):
    """A ParsedName the way names.parse_name would roughly produce it."""
    return ParsedName(raw=title, title=title, norm_title=title.lower(), year=year,
                      confidence="high" if year else "low")


def tmdb(http, **kw):
    kw.setdefault("api_key", V3_KEY)
    return online.TmdbClient(http_get=http, min_interval=0, **kw)


def fanart_client(http, **kw):
    return online.FanartClient(FANART_KEY, http_get=http, min_interval=0, **kw)


@contextlib.contextmanager
def fallback_names():
    """Force the built-in title helpers (as if names.py did not exist)."""
    with mock.patch.object(online, "_names_module", return_value=None):
        yield


NAME_MODES = (("built-in fallback", fallback_names),
              ("names.py if importable", contextlib.nullcontext))

KFP_RESULTS = [  # sequels listed first and more popular on purpose
    {"id": 49444, "title": "Kung Fu Panda 2", "original_title": "Kung Fu Panda 2",
     "release_date": "2011-05-25", "popularity": 95.0, "vote_count": 9500},
    {"id": 140300, "title": "Kung Fu Panda 3", "original_title": "Kung Fu Panda 3",
     "release_date": "2016-01-23", "popularity": 80.0, "vote_count": 9200},
    {"id": 9502, "title": "Kung Fu Panda", "original_title": "Kung Fu Panda",
     "release_date": "2008-06-04", "popularity": 60.0, "vote_count": 9000},
]

KFP_DETAILS = {
    "id": 9502, "title": "Kung Fu Panda", "original_title": "Kung Fu Panda",
    "release_date": "2008-06-04", "imdb_id": "tt0441773", "runtime": 90,
    "poster_path": "/top_poster.jpg", "backdrop_path": "/top_backdrop.jpg",
    "belongs_to_collection": {"id": 77816, "name": "Kung Fu Panda Collection",
                              "poster_path": "/coll.jpg"},
    "external_ids": {"imdb_id": "tt0441773", "wikidata_id": "Q11930"},
    "images": {
        "posters": [
            {"file_path": "/p_de.jpg", "iso_639_1": "de", "vote_average": 9.0,
             "vote_count": 20, "width": 2000},
            {"file_path": "/p_en_low.jpg", "iso_639_1": "en", "vote_average": 5.0,
             "vote_count": 3, "width": 2000},
            {"file_path": "/p_en_best.jpg", "iso_639_1": "en", "vote_average": 5.6,
             "vote_count": 10, "width": 2000},
            {"file_path": "/p_textless.jpg", "iso_639_1": None, "vote_average": 5.3,
             "vote_count": 8, "width": 2000},
        ],
        "backdrops": [
            {"file_path": "/b_en.jpg", "iso_639_1": "en", "vote_average": 6.0,
             "vote_count": 9, "width": 3840},
            {"file_path": "/b_textless.jpg", "iso_639_1": None, "vote_average": 5.0,
             "vote_count": 2, "width": 1920},
        ],
        "logos": [
            {"file_path": "/logo.svg", "iso_639_1": "en", "vote_average": 6.0},
            {"file_path": "/logo.png", "iso_639_1": "en", "vote_average": 5.0},
        ],
    },
}

FA = "https://assets.fanart.tv/fanart/movies/9502/"
FANART_KFP = {
    "name": "Kung Fu Panda", "tmdb_id": "9502", "imdb_id": "tt0441773",
    "hdmovielogo": [
        {"id": "11", "url": FA + "hdmovielogo/de.png", "lang": "de", "likes": "10"},
        {"id": "12", "url": FA + "hdmovielogo/en-2.png", "lang": "en", "likes": "2"},
        {"id": "13", "url": FA + "hdmovielogo/en-5.png", "lang": "en", "likes": "5"},
    ],
    "movielogo": [{"id": "14", "url": FA + "movielogo/sd.png", "lang": "en", "likes": "50"}],
    "hdmovieclearart": [{"id": "21", "url": FA + "hdmovieclearart/a.png", "lang": "en",
                         "likes": "1"}],
    "moviedisc": [{"id": "31", "url": FA + "moviedisc/d.png", "lang": "en", "likes": "0",
                   "disc": "1", "disc_type": "bluray"}],
    "moviebanner": [{"id": "41", "url": FA + "moviebanner/b.jpg", "lang": "en", "likes": "3"}],
    "moviethumb": [{"id": "51", "url": FA + "moviethumb/t.jpg", "lang": "en", "likes": "2"}],
    "movieposter": [{"id": "61", "url": FA + "movieposter/p.jpg", "lang": "en", "likes": "4"},
                    {"id": "62", "url": FA + "movieposter/p00.jpg", "lang": "00",
                     "likes": "1"}],
    "moviebackground": [{"id": "71", "url": FA + "moviebackground/bg.jpg", "lang": "",
                         "likes": "2"}],
}


def kfp_routes(search=None, details=None):
    """Routes for a TMDB fake: search results and movie details for Kung Fu Panda."""
    return [
        ("/3/search/movie", (200, jb({"page": 1, "results": KFP_RESULTS if search is None
                                      else search}))),
        ("/3/movie/9502", (200, jb(KFP_DETAILS if details is None else details))),
    ]


# ---------------------------------------------------------------------------
# configuration and keys
# ---------------------------------------------------------------------------

class ConfigTests(unittest.TestCase):
    def write_config(self, folder, data, raw=None, encoding="utf-8"):
        path = os.path.join(folder, online.CONFIG_FILENAME)
        with open(path, "w", encoding=encoding) as fh:
            fh.write(raw if raw is not None else json.dumps(data))
        return path

    def test_reads_config_local_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_config(tmp, {"tmdb_api_key": " %s " % V3_KEY,
                                    "tmdb_read_token": V4_TOKEN,
                                    "fanart_api_key": FANART_KEY, "other": "x"})
            cfg = online.load_config(tmp, environ={})
        self.assertEqual(cfg, {"tmdb_api_key": V3_KEY, "tmdb_read_token": V4_TOKEN,
                               "fanart_api_key": FANART_KEY})

    def test_env_vars_override_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_config(tmp, {"tmdb_api_key": "from-file", "fanart_api_key": "fan-file"})
            env = {"PLEXFIXER_TMDB_KEY": "from-env", "PLEXFIXER_TMDB_TOKEN": "tok-env",
                   "PLEXFIXER_FANART_KEY": ""}  # empty env var does not override
            cfg = online.load_config(tmp, environ=env)
        self.assertEqual(cfg["tmdb_api_key"], "from-env")
        self.assertEqual(cfg["tmdb_read_token"], "tok-env")
        self.assertEqual(cfg["fanart_api_key"], "fan-file")

    def test_uses_os_environ_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_config(tmp, {"fanart_api_key": "fan-file"})
            patched = {"PLEXFIXER_FANART_KEY": "fan-env", "PLEXFIXER_TMDB_KEY": "",
                       "PLEXFIXER_TMDB_TOKEN": ""}
            with mock.patch.dict(os.environ, patched):
                cfg = online.load_config(tmp)
        self.assertEqual(cfg["fanart_api_key"], "fan-env")
        self.assertIsNone(cfg["tmdb_api_key"])

    def test_no_file_means_no_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = online.load_config(tmp, environ={})
        self.assertEqual(cfg, {"tmdb_api_key": None, "tmdb_read_token": None,
                               "fanart_api_key": None})
        self.assertEqual(online.missing_keys(cfg), ["TMDB", "fanart.tv"])

    def test_bom_and_placeholders(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = {"tmdb_api_key": "paste your TMDB API key here", "fanart_api_key": "abc"}
            self.write_config(tmp, None, raw=json.dumps(data), encoding="utf-8-sig")
            cfg = online.load_config(tmp, environ={})
        self.assertIsNone(cfg["tmdb_api_key"])
        self.assertEqual(cfg["fanart_api_key"], "abc")
        self.assertEqual(online.missing_keys(cfg), ["TMDB"])

    def test_broken_json_gives_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_config(tmp, None, raw='{"tmdb_api_key": "abc",}')
            with self.assertRaises(ValueError) as ctx:
                online.load_config(tmp, environ={})
            self.assertIn("not valid JSON", str(ctx.exception))
            self.write_config(tmp, None, raw='["abc"]')
            with self.assertRaises(ValueError):
                online.load_config(tmp, environ={})

    def test_default_project_dir_is_the_project(self):
        self.assertTrue(os.path.isdir(os.path.join(online.default_project_dir(), "plexfixer")))


class MissingKeyTests(unittest.TestCase):
    def assert_helpful(self, message):
        for text in ("themoviedb.org", "Settings -> API", "fanart.tv", "personal API key",
                     "config.local.json", "project folder", "PLEXFIXER_TMDB_KEY"):
            self.assertIn(text, message)

    def test_tmdb_without_keys(self):
        for kwargs in ({}, {"api_key": ""}, {"api_key": "paste your TMDB API key here"}):
            with self.assertRaises(ValueError) as ctx:
                online.TmdbClient(http_get=never_called, **kwargs)
            self.assertIsInstance(ctx.exception, online.MissingKeysError)
            self.assert_helpful(str(ctx.exception))
            self.assertIn("TMDB key", str(ctx.exception))

    def test_fanart_without_key(self):
        for key in (None, "", "   "):
            with self.assertRaises(ValueError) as ctx:
                online.FanartClient(key, http_get=never_called)
            self.assert_helpful(str(ctx.exception))
            self.assertIn("fanart.tv key", str(ctx.exception))

    def test_build_lookup(self):
        lookup = online.build_lookup({"tmdb_api_key": V3_KEY, "fanart_api_key": None},
                                     http_get=never_called)
        self.assertIsNone(lookup.fanart)
        lookup = online.build_lookup({"tmdb_read_token": V4_TOKEN, "fanart_api_key": "k"},
                                     http_get=never_called)
        self.assertIsNotNone(lookup.fanart)
        with self.assertRaises(online.MissingKeysError):
            online.build_lookup({"fanart_api_key": "k"}, http_get=never_called)


# ---------------------------------------------------------------------------
# TMDB client
# ---------------------------------------------------------------------------

class TmdbClientTests(unittest.TestCase):
    def test_v3_key_goes_in_the_query(self):
        http = FakeHttp(kfp_routes())
        client = tmdb(http)
        self.assertEqual(client.auth_mode, "v3")
        client.search_movie("Kung Fu Panda")
        url, headers = http.calls[0]
        self.assertEqual(qs(url)["api_key"], [V3_KEY])
        self.assertNotIn("Authorization", headers)
        self.assertTrue(url.startswith("https://api.themoviedb.org/3/search/movie?"))

    def test_v4_token_goes_in_a_bearer_header(self):
        http = FakeHttp(kfp_routes())
        client = tmdb(http, api_key=None, read_token=V4_TOKEN)
        self.assertEqual(client.auth_mode, "v4")
        client.search_movie("Kung Fu Panda")
        url, headers = http.calls[0]
        self.assertEqual(headers["Authorization"], "Bearer " + V4_TOKEN)
        self.assertNotIn("api_key", qs(url))

    def test_token_pasted_as_api_key_and_both_given(self):
        for kwargs in ({"api_key": V4_TOKEN}, {"api_key": V3_KEY, "read_token": V4_TOKEN}):
            http = FakeHttp(kfp_routes())
            tmdb(http, **kwargs).search_movie("x")
            url, headers = http.calls[0]
            self.assertEqual(headers["Authorization"], "Bearer " + V4_TOKEN)
            self.assertNotIn("api_key", qs(url))

    def test_titles_are_url_encoded(self):
        http = FakeHttp([("/3/search/movie", (200, jb({"results": []})))])
        client = tmdb(http)
        cases = [("Fast & Furious", "query=Fast%20%26%20Furious&"),
                 ("Star Wars: Episode IV", "query=Star%20Wars%3A%20Episode%20IV&"),
                 ("Amélie", "query=Am%C3%A9lie&"),
                 ("Léon: The Professional & Co / 100%", None)]
        for title, fragment in cases:
            client.search_movie(title)
            url = http.calls[-1][0]
            if fragment:
                self.assertIn(fragment, url)
            self.assertEqual(qs(url)["query"], [title])
            self.assertEqual(url.count("&"), 4, url)   # only the separators between 5 params

    def test_search_with_and_without_year(self):
        http = FakeHttp(kfp_routes())
        client = tmdb(http)
        results = client.search_movie("Kung Fu Panda", 2008)
        self.assertEqual([r["id"] for r in results], [49444, 140300, 9502])
        with_year = qs(http.calls[0][0])
        self.assertEqual(with_year["year"], ["2008"])
        self.assertEqual(with_year["include_adult"], ["false"])
        client.search_movie("Kung Fu Panda")
        self.assertNotIn("year", qs(http.calls[1][0]))

    def test_movie_details_request(self):
        http = FakeHttp(kfp_routes())
        details = tmdb(http).movie(9502)
        self.assertEqual(details["imdb_id"], "tt0441773")
        url = http.calls[0][0]
        self.assertTrue(url.startswith("https://api.themoviedb.org/3/movie/9502?"))
        self.assertIn("append_to_response=external_ids,images", url)
        self.assertEqual(qs(url)["include_image_language"], ["en,null"])

    def test_movie_404_is_empty(self):
        http = FakeHttp([("/3/movie/1", (404, b'{"status_code":34}'))])
        self.assertEqual(tmdb(http).movie(1), {})

    def test_find_imdb_and_collection(self):
        http = FakeHttp([
            ("/3/find/tt0441773", (200, jb({"movie_results": [{"id": 9502}],
                                            "tv_results": []}))),
            ("/3/find/tt0000001", (200, jb({"movie_results": []}))),
            ("/3/collection/77816", (200, jb({"id": 77816, "name": "Kung Fu Panda Collection",
                                              "parts": [{"id": 9502}]}))),
        ])
        client = tmdb(http)
        self.assertEqual(client.find_imdb("TT0441773"), 9502)
        self.assertEqual(qs(http.calls[0][0])["external_source"], ["imdb_id"])
        self.assertIsNone(client.find_imdb("tt0000001"))
        calls = len(http.calls)
        self.assertIsNone(client.find_imdb("nm0001"))   # not an IMDb title id: no request
        self.assertEqual(len(http.calls), calls)
        self.assertEqual(client.collection(77816)["name"], "Kung Fu Panda Collection")

    def test_429_then_200_is_retried(self):
        http = FakeHttp(queue=[(429, b'{"status_code":25}'),
                               (200, jb({"results": KFP_RESULTS}))])
        with mock.patch.object(online, "_sleep") as sleep:
            results = tmdb(http).search_movie("Kung Fu Panda")
        self.assertEqual(len(results), 3)
        self.assertEqual(len(http.calls), 2)
        sleep.assert_called_once_with(1.0)

    def test_429_three_times_gives_a_clear_error(self):
        http = FakeHttp(queue=[(429, b"")] * 5)
        with mock.patch.object(online, "_sleep") as sleep:
            with self.assertRaises(online.OnlineError) as ctx:
                tmdb(http).search_movie("Kung Fu Panda")
        self.assertEqual(len(http.calls), 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1.0, 2.0])
        message = str(ctx.exception)
        self.assertIn("429", message)
        self.assertIn("3 tries", message)
        self.assertIn("Wait a minute", message)

    def test_server_error_and_network_error_are_retried(self):
        http = FakeHttp(queue=[(503, b""), OSError("connection reset"),
                               (200, jb({"results": []}))])
        with mock.patch.object(online, "_sleep"):
            self.assertEqual(tmdb(http).search_movie("x"), [])
        self.assertEqual(len(http.calls), 3)
        http = FakeHttp(queue=[online.OnlineError("Could not reach api.themoviedb.org: x.")] * 3)
        with mock.patch.object(online, "_sleep"):
            with self.assertRaises(online.OnlineError) as ctx:
                tmdb(http).search_movie("x")
        self.assertIn("internet connection", str(ctx.exception))

    def test_other_errors_are_not_retried(self):
        http = FakeHttp(queue=[(400, b"bad")])
        with self.assertRaises(online.OnlineError) as ctx:
            tmdb(http).search_movie("x")
        self.assertEqual(len(http.calls), 1)
        self.assertNotIn(V3_KEY, str(ctx.exception))
        http = FakeHttp(queue=[(200, b"<html>not json</html>")])
        with self.assertRaises(online.OnlineError) as ctx:
            tmdb(http).search_movie("x")
        self.assertIn("not valid JSON", str(ctx.exception))

    def test_rejected_key_is_an_auth_error_without_the_key(self):
        http = FakeHttp(queue=[(401, b'{"status_code":7}')])
        with self.assertRaises(online.AuthError) as ctx:
            tmdb(http).movie(9502)
        self.assertNotIn(V3_KEY, str(ctx.exception))
        self.assertIn("config.local.json", str(ctx.exception))

    def test_min_interval_spaces_requests(self):
        http = FakeHttp([("/3/search/movie", (200, jb({"results": []})))])
        client = online.TmdbClient(api_key=V3_KEY, http_get=http, min_interval=0.5)
        fake_time = mock.Mock()
        fake_time.monotonic.side_effect = [100.0, 100.1]
        with mock.patch.object(online, "time", fake_time):
            client.search_movie("a")
            client.search_movie("b")
        fake_time.sleep.assert_called_once()
        self.assertAlmostEqual(fake_time.sleep.call_args.args[0], 0.4, places=6)


class CacheTests(unittest.TestCase):
    def test_disk_cache_hit_avoids_a_second_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = FakeHttp(kfp_routes())
            data = tmdb(first, cache_dir=tmp).movie(9502)
            self.assertEqual(len(first.calls), 1)
            # a NEW client (so it is the disk, not memory); the v4 client shares the entry
            for kwargs in ({}, {"api_key": None, "read_token": V4_TOKEN}):
                again = tmdb(never_called, cache_dir=tmp, **kwargs).movie(9502)
                self.assertEqual(again, data)
            files = []
            for folder, _dirs, names in os.walk(tmp):
                files += [os.path.join(folder, n) for n in names]
            self.assertEqual(len(files), 1)
            self.assertTrue(files[0].startswith(os.path.join(tmp, "tmdb")))
            with open(files[0], encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn(V3_KEY, text)
            self.assertNotIn(V3_KEY, os.path.basename(files[0]))

    def test_old_or_broken_cache_entries_are_refetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmdb(FakeHttp(kfp_routes()), cache_dir=tmp).movie(9502)
            folder = os.path.join(tmp, "tmdb")
            path = os.path.join(folder, os.listdir(folder)[0])
            with open(path, encoding="utf-8") as fh:
                entry = json.load(fh)
            entry["fetched_at"] = time.time() - 40 * 86400   # older than 30 days
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(entry, fh)
            http = FakeHttp(kfp_routes())
            tmdb(http, cache_dir=tmp).movie(9502)
            self.assertEqual(len(http.calls), 1)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{broken")
            http = FakeHttp(kfp_routes())
            self.assertEqual(tmdb(http, cache_dir=tmp).movie(9502)["id"], 9502)
            self.assertEqual(len(http.calls), 1)

    def test_fanart_404_is_cached_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            http = FakeHttp([("/v3/movies/", (404, b'{"status":"error"}'))])
            self.assertEqual(fanart_client(http, cache_dir=tmp).movie_art(1), {})
            self.assertEqual(fanart_client(never_called, cache_dir=tmp).movie_art(1), {})
            self.assertEqual(len(http.calls), 1)

    def test_threads_share_one_cache_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            http = FakeHttp(kfp_routes())
            client = tmdb(http, cache_dir=tmp)
            with ThreadPoolExecutor(max_workers=8) as pool:
                ids = list(pool.map(lambda _: client.movie(9502)["id"], range(32)))
            self.assertEqual(set(ids), {9502})
            leftovers = [n for n in os.listdir(os.path.join(tmp, "tmdb")) if n.startswith(".tmp")]
            self.assertEqual(leftovers, [])


# ---------------------------------------------------------------------------
# fanart.tv client
# ---------------------------------------------------------------------------

class FanartClientTests(unittest.TestCase):
    def test_movie_art_request(self):
        http = FakeHttp([("/v3/movies/9502", (200, jb(FANART_KFP)))])
        art = fanart_client(http).movie_art(9502)
        self.assertEqual(art["hdmovielogo"][0]["lang"], "de")
        url, headers = http.calls[0]
        self.assertEqual(url, "https://webservice.fanart.tv/v3/movies/9502?api_key=" + FANART_KEY)
        self.assertIn("User-Agent", headers)

    def test_404_and_error_bodies_are_empty(self):
        http = FakeHttp(queue=[(404, b'{"status":"error","error message":"Not found"}'),
                               (200, b'{"status":"error","error message":"Not found"}')])
        client = fanart_client(http)
        self.assertEqual(client.movie_art(123), {})
        self.assertEqual(client.movie_art(124), {})

    def test_rejected_key(self):
        http = FakeHttp(queue=[(401, b'{"status":"error","error message":"Invalid API key"}')])
        with self.assertRaises(online.AuthError) as ctx:
            fanart_client(http).movie_art(9502)
        self.assertNotIn(FANART_KEY, str(ctx.exception))

    def test_no_id_no_request(self):
        client = fanart_client(never_called)
        self.assertEqual(client.movie_art(None), {})
        self.assertEqual(client.movie_art("  "), {})


class DefaultTransportTests(unittest.TestCase):
    """urllib_get with urlopen mocked: still no network."""

    class FakeResponse:
        status = 200

        def __init__(self, body):
            self.body = body

        def read(self, limit=-1):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def test_success_passes_headers_and_timeout(self):
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["req"], seen["timeout"] = req, timeout
            return self.FakeResponse(b'{"ok": true}')
        with mock.patch.object(online.urllib.request, "urlopen", fake_urlopen):
            status, body = online.urllib_get("https://api.themoviedb.org/3/x",
                                             {"User-Agent": online.USER_AGENT})
        self.assertEqual((status, body), (200, b'{"ok": true}'))
        self.assertEqual(seen["timeout"], 20.0)
        self.assertEqual(seen["req"].get_header("User-agent"), online.USER_AGENT)

    def test_http_errors_become_status_codes(self):
        error = urllib.error.HTTPError("https://x/", 429, "Too Many Requests", {},
                                       io.BytesIO(b'{"status_code":25}'))
        with mock.patch.object(online.urllib.request, "urlopen", side_effect=error):
            self.assertEqual(online.urllib_get("https://x/", {}), (429, b'{"status_code":25}'))

    def test_network_problems_raise_plain_english(self):
        cert = urllib.error.URLError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
        with mock.patch.object(online.urllib.request, "urlopen", side_effect=cert):
            with self.assertRaises(online.OnlineError) as ctx:
                online.urllib_get("https://api.themoviedb.org/3/x?api_key=" + V3_KEY, {})
        self.assertIn("Could not reach api.themoviedb.org", str(ctx.exception))
        self.assertIn("Install Certificates", str(ctx.exception))
        self.assertNotIn(V3_KEY, str(ctx.exception))
        with mock.patch.object(online.urllib.request, "urlopen",
                               side_effect=TimeoutError("timed out")):
            with self.assertRaises(online.OnlineError):
                online.urllib_get("https://webservice.fanart.tv/v3/movies/1", {})


# ---------------------------------------------------------------------------
# matching
# ---------------------------------------------------------------------------

class BestMatchTests(unittest.TestCase):
    def in_each_mode(self, check):
        """Run check() with the built-in title helpers and with names.py (if importable)."""
        for label, ctx in NAME_MODES:
            with self.subTest(names=label), ctx():
                check()

    def test_kung_fu_panda_2008_beats_the_sequels(self):
        def check():
            self.assertEqual(online.best_match(pn("Kung Fu Panda", 2008), KFP_RESULTS),
                             (9502, "high"))
            self.assertEqual(online.best_match(pn("Kung Fu Panda 3", 2016), KFP_RESULTS),
                             (140300, "high"))
            self.assertEqual(online.best_match(pn("Kung Fu Panda 2"), KFP_RESULTS)[0], 49444)
        self.in_each_mode(check)

    def test_close_tie_is_low_confidence(self):
        results = [
            {"id": 251, "title": "Ghost", "release_date": "1990-07-13",
             "popularity": 30.0, "vote_count": 3000},
            {"id": 99001, "title": "Ghost", "release_date": "1990-03-01",
             "popularity": 29.0, "vote_count": 2900},
        ]
        def check():
            tid, conf = online.best_match(pn("Ghost", 1990), results)
            self.assertEqual(conf, "low")
            self.assertEqual(tid, 251)
            self.assertEqual(online.best_match(pn("Ghost", 1990), results[::-1]), (tid, conf))
        self.in_each_mode(check)

    def test_without_a_year_confidence_is_at_most_medium(self):
        def check():
            self.assertEqual(online.best_match(pn("Kung Fu Panda"), KFP_RESULTS),
                             (9502, "medium"))
            only = [KFP_RESULTS[2]]
            self.assertEqual(online.best_match(pn("Kung Fu Panda"), only), (9502, "medium"))
        self.in_each_mode(check)

    def test_year_off_by_one_or_more(self):
        def check():
            self.assertEqual(online.best_match(pn("Kung Fu Panda", 2009), [KFP_RESULTS[2]]),
                             (9502, "medium"))
            self.assertEqual(online.best_match(pn("Kung Fu Panda", 2001), [KFP_RESULTS[2]]),
                             (9502, "low"))
        self.in_each_mode(check)

    def test_sequel_number_mismatch_is_never_high(self):
        def check():
            # only "Kung Fu Panda 2" comes back, its year matches, but the number does not
            tid, conf = online.best_match(pn("Kung Fu Panda", 2011), [KFP_RESULTS[0]])
            self.assertEqual(tid, 49444)
            self.assertIn(conf, ("medium", "low"))
            tid, conf = online.best_match(pn("Iron Man 1", 2008), [
                {"id": 1726, "title": "Iron Man", "release_date": "2008-04-30"}])
            self.assertEqual((tid, conf), (1726, "high"))    # a trailing "1" is not a number
        self.in_each_mode(check)

    def test_no_plausible_result(self):
        def check():
            self.assertEqual(online.best_match(pn("Kung Fu Panda", 2008), []), (None, "low"))
            self.assertEqual(online.best_match(pn("Totally Unrelated Picture", 2008),
                                               KFP_RESULTS), (None, "low"))
            self.assertEqual(online.best_match(pn("", 2008), KFP_RESULTS), (None, "low"))
        self.in_each_mode(check)

    def test_spelling_variants_and_original_title(self):
        results = [{"id": 36657, "title": "X-Men", "release_date": "2000-07-13",
                    "vote_count": 11000},
                   {"id": 36658, "title": "X2", "original_title": "X2",
                    "release_date": "2003-04-27", "vote_count": 9000},
                   {"id": 194, "title": "Amelie", "original_title":
                    "Le Fabuleux Destin d'Amélie Poulain", "release_date": "2001-04-25",
                    "vote_count": 10000}]
        def check():
            self.assertEqual(online.best_match(pn("X Men", 2000), results), (36657, "high"))
            self.assertEqual(online.best_match(pn("xmen", 2000), results), (36657, "high"))
            self.assertEqual(online.best_match(
                pn("Le Fabuleux Destin d Amelie Poulain", 2001), results), (194, "high"))
        self.in_each_mode(check)

    def test_runtime_breaks_a_tie_when_results_carry_it(self):
        results = [dict(KFP_RESULTS[2], id=1, runtime=30),
                   dict(KFP_RESULTS[2], id=2, runtime=92)]
        def check():
            self.assertEqual(online.best_match(pn("Kung Fu Panda", 2008), results,
                                               duration_s=90 * 60), (2, "high"))
            self.assertEqual(online.best_match(pn("Kung Fu Panda", 2008), results[:1],
                                               duration_s=90 * 60), (1, "low"))
        self.in_each_mode(check)

    def test_works_when_names_module_cannot_be_imported(self):
        import plexfixer
        saved = plexfixer.__dict__.pop("names", None)   # "from plexfixer import names" uses it
        try:
            with mock.patch.dict(sys.modules, {"plexfixer.names": None}), \
                    mock.patch.object(online, "_names_cache", []):
                self.assertIsNone(online._names_module())
                self.assertEqual(online.best_match(pn("Kung Fu Panda", 2008), KFP_RESULTS),
                                 (9502, "high"))
        finally:
            if saved is not None:
                plexfixer.names = saved

    def test_fallback_normaliser(self):
        self.assertEqual(online._fallback_norm("X-Men: Days of Future Past"),
                         "xmen days of future past")
        self.assertEqual(online._fallback_norm("X Men"), online._fallback_norm("X-Men"))
        self.assertEqual(online._fallback_norm("Amélie & Co."), "amelie and co")
        self.assertEqual(online._fallback_norm("Rocky II"), "rocky 2")
        self.assertEqual(online._fallback_norm("Ocean's Eleven"), "oceans eleven")
        self.assertEqual(online._fallback_norm("A Quiet Place"), "a quiet place")

    def test_runtime_fit(self):
        self.assertEqual(online.runtime_fit(90, 90 * 60 + 300), "match")
        self.assertEqual(online.runtime_fit(90, 90 * 60 + 1000), "close")
        self.assertEqual(online.runtime_fit(90, 30 * 60), "mismatch")
        self.assertIsNone(online.runtime_fit(0, 5400))
        self.assertIsNone(online.runtime_fit(90, None))


# ---------------------------------------------------------------------------
# artwork
# ---------------------------------------------------------------------------

class ChooseArtworkTests(unittest.TestCase):
    def test_full_choice(self):
        art = online.choose_artwork(KFP_DETAILS, FANART_KFP)
        base = online.TMDB_IMAGE_BASE
        self.assertEqual(base, "https://image.tmdb.org/t/p/original")
        self.assertEqual(art, {
            "poster": base + "/p_en_best.jpg",          # en first, then most votes
            "fanart": base + "/b_textless.jpg",          # textless backdrop first
            "banner": FA + "moviebanner/b.jpg",
            "clearart": FA + "hdmovieclearart/a.png",
            "clearlogo": FA + "hdmovielogo/en-5.png",   # en first, then most likes; HD over SD
            "discart": FA + "moviedisc/d.png",
            "landscape": FA + "moviethumb/t.jpg",
            "keyart": base + "/p_textless.jpg",          # iso_639_1 null poster
        })
        self.assertEqual(list(art), [t for t in ART_TYPES if t in art])

    def test_lang_parameter_comes_first(self):
        art = online.choose_artwork(KFP_DETAILS, FANART_KFP, lang="de")
        self.assertEqual(art["clearlogo"], FA + "hdmovielogo/de.png")
        self.assertEqual(art["poster"], online.TMDB_IMAGE_BASE + "/p_de.jpg")
        self.assertEqual(art["fanart"], online.TMDB_IMAGE_BASE + "/b_textless.jpg")

    def test_most_likes_within_a_language(self):
        logos = {"hdmovielogo": [
            {"id": "1", "url": "https://x/fr.png", "lang": "fr", "likes": "9"},
            {"id": "2", "url": "https://x/en-1.png", "lang": "en", "likes": "1"},
            {"id": "3", "url": "https://x/en-7.png", "lang": "en", "likes": "7"},
            {"id": "4", "url": "https://x/en-7b.png", "lang": "en", "likes": 7}]}
        self.assertEqual(online.choose_artwork({}, logos)["clearlogo"], "https://x/en-7.png")
        no_en = {"hdmovielogo": logos["hdmovielogo"][:1]}
        self.assertEqual(online.choose_artwork({}, no_en)["clearlogo"], "https://x/fr.png")

    def test_fanart_tv_fallbacks_and_sd_lists(self):
        fan = {"movieposter": FANART_KFP["movieposter"],
               "moviebackground": FANART_KFP["moviebackground"],
               "movielogo": FANART_KFP["movielogo"],
               "movieart": [{"id": "9", "url": "http://assets.fanart.tv/fanart/movies/1/a.png",
                             "lang": "en", "likes": "0"}]}
        art = online.choose_artwork({}, fan)
        self.assertEqual(art["poster"], FA + "movieposter/p.jpg")
        self.assertEqual(art["keyart"], FA + "movieposter/p00.jpg")   # lang "00" = textless
        self.assertEqual(art["fanart"], FA + "moviebackground/bg.jpg")
        self.assertEqual(art["clearlogo"], FA + "movielogo/sd.png")
        self.assertEqual(art["clearart"], "https://assets.fanart.tv/fanart/movies/1/a.png")

    def test_tmdb_top_level_paths_and_png_logo_fallback(self):
        details = dict(KFP_DETAILS, images={"logos": KFP_DETAILS["images"]["logos"]})
        art = online.choose_artwork(details, {})
        self.assertEqual(art, {
            "poster": online.TMDB_IMAGE_BASE + "/top_poster.jpg",
            "fanart": online.TMDB_IMAGE_BASE + "/top_backdrop.jpg",
            "clearlogo": online.TMDB_IMAGE_BASE + "/logo.png",   # never the .svg
        })

    def test_keyart_left_out_when_it_is_the_poster(self):
        only_textless = {"images": {"posters": [KFP_DETAILS["images"]["posters"][3]]}}
        art = online.choose_artwork(only_textless, None)
        self.assertEqual(art, {"poster": online.TMDB_IMAGE_BASE + "/p_textless.jpg"})

    def test_empty_inputs(self):
        self.assertEqual(online.choose_artwork(None, None), {})
        self.assertEqual(online.choose_artwork({}, {"hdmovielogo": [{"url": ""}]}), {})


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------

EXPECTED_KFP = {"tmdb_id": 9502, "imdb_id": "tt0441773", "title": "Kung Fu Panda",
                "year": 2008, "collection": "Kung Fu Panda Collection",
                "collection_id": 77816, "confidence": "high"}


class LookupTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(online, "_sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_identify_returns_ids_title_year_collection(self):
        http = FakeHttp(kfp_routes())
        lookup = online.Lookup(tmdb(http))
        self.assertEqual(lookup.identify(pn("Kung Fu Panda", 2008), duration_s=91 * 60),
                         EXPECTED_KFP)
        self.assertEqual(len(http.calls), 2)       # one search, one details request
        self.assertEqual(lookup.errors, [])

    def test_imdb_id_from_external_ids(self):
        details = dict(KFP_DETAILS, imdb_id=None)
        lookup = online.Lookup(tmdb(FakeHttp(kfp_routes(details=details))))
        self.assertEqual(lookup.identify(pn("Kung Fu Panda", 2008))["imdb_id"], "tt0441773")

    def test_retries_the_search_without_the_year(self):
        def search(url):
            return (200, jb({"results": [] if "year=" in url else KFP_RESULTS}))
        http = FakeHttp([("/3/search/movie", search), kfp_routes()[1]])
        info = online.Lookup(tmdb(http)).identify(pn("Kung Fu Panda", 2009))
        self.assertEqual(info["tmdb_id"], 9502)
        self.assertEqual(info["confidence"], "medium")      # the name's year was off by one
        searches = [u for u in http.urls() if "/search/" in u]
        self.assertEqual(len(searches), 2)
        self.assertEqual(qs(searches[0])["year"], ["2009"])
        self.assertNotIn("year", qs(searches[1]))

    def test_no_match_returns_none(self):
        http = FakeHttp(kfp_routes(search=[{"id": 5, "title": "Something Else Entirely",
                                            "release_date": "2008-01-01"}]))
        lookup = online.Lookup(tmdb(http))
        self.assertIsNone(lookup.identify(pn("Kung Fu Panda", 2008)))
        self.assertFalse(any("/3/movie/" in u for u in http.urls()))
        self.assertIsNone(lookup.identify(pn("", 2008)))
        self.assertIsNone(lookup.identify(None))

    def test_runtime_mismatch_lowers_confidence(self):
        lookup = online.Lookup(tmdb(FakeHttp(kfp_routes())))
        self.assertEqual(lookup.identify(pn("Kung Fu Panda", 2008),
                                         duration_s=25 * 60)["confidence"], "low")

    def test_details_missing_falls_back_to_the_search_row(self):
        http = FakeHttp([kfp_routes()[0], ("/3/movie/9502", (404, b"{}"))])
        info = online.Lookup(tmdb(http)).identify(pn("Kung Fu Panda", 2008))
        self.assertEqual(info, dict(EXPECTED_KFP, imdb_id=None, collection=None,
                                    collection_id=None))

    def test_describe_and_identify_imdb(self):
        http = FakeHttp([("/3/find/tt0441773", (200, jb({"movie_results": [{"id": 9502}]}))),
                         kfp_routes()[1]])
        lookup = online.Lookup(tmdb(http))
        self.assertEqual(lookup.describe(9502), EXPECTED_KFP)
        self.assertEqual(lookup.identify_imdb("tt0441773"), EXPECTED_KFP)
        self.assertIsNone(lookup.identify_imdb("garbage"))

    def test_service_trouble_is_recorded_not_raised(self):
        http = FakeHttp([("/3/search/movie", (500, b""))])
        lookup = online.Lookup(tmdb(http), max_failures=2)
        self.assertIsNone(lookup.identify(pn("Kung Fu Panda", 2008)))
        self.assertIsNone(lookup.disabled_reason)
        self.assertIsNone(lookup.identify(pn("Kung Fu Panda", 2008)))
        self.assertEqual(len(lookup.errors), 1)          # the same message only once
        self.assertIn("HTTP 500", lookup.errors[0])
        self.assertIn("2 failures in a row", lookup.disabled_reason)
        calls = len(http.calls)
        self.assertIsNone(lookup.identify(pn("Kung Fu Panda", 2008)))
        self.assertEqual(len(http.calls), calls)        # stopped: no more requests

    def test_rejected_tmdb_key_stops_the_lookup(self):
        http = FakeHttp([("/3/search/movie", (401, b""))])
        lookup = online.Lookup(tmdb(http))
        self.assertIsNone(lookup.identify(pn("Kung Fu Panda", 2008)))
        self.assertIn("did not accept", lookup.disabled_reason)
        self.assertNotIn(V3_KEY, lookup.disabled_reason)
        self.assertIsNone(lookup.identify(pn("Kung Fu Panda", 2008)))
        self.assertEqual(len(http.calls), 1)

    def test_artwork_urls(self):
        lookup = online.Lookup(tmdb(FakeHttp(kfp_routes())),
                               fanart_client(FakeHttp([("/v3/movies/9502",
                                                        (200, jb(FANART_KFP)))])))
        self.assertEqual(lookup.artwork_urls(9502), online.choose_artwork(KFP_DETAILS,
                                                                         FANART_KFP))

    def test_bad_fanart_key_keeps_tmdb_working(self):
        fan_http = FakeHttp([("/v3/movies/", (401, b""))])
        lookup = online.Lookup(tmdb(FakeHttp(kfp_routes())), fanart_client(fan_http))
        art = lookup.artwork_urls(9502)
        self.assertEqual(art["poster"], online.TMDB_IMAGE_BASE + "/p_en_best.jpg")
        self.assertNotIn("clearart", art)
        self.assertIsNone(lookup.disabled_reason)
        self.assertIn("fanart.tv", lookup.fanart_disabled_reason)
        lookup.artwork_urls(9502)
        self.assertEqual(len(fan_http.calls), 1)        # fanart.tv not asked again
        self.assertEqual(lookup.identify(pn("Kung Fu Panda", 2008)), EXPECTED_KFP)


# ---------------------------------------------------------------------------
# real library names (private fixture; skipped when absent)
# ---------------------------------------------------------------------------

class RealListingTests(unittest.TestCase):
    def test_every_real_folder_name_round_trips_through_the_search_url(self):
        if not os.path.exists(REAL_LISTING):
            self.skipTest("private real listing not present")
        from plexfixer.fsview import ListingFS
        fs = ListingFS.from_tsv(REAL_LISTING)
        names = [e.name for e in fs.listdir("") if e.is_dir]
        http = FakeHttp([("/3/search/movie", (200, jb({"results": []})))])
        client = tmdb(http)
        for name in names:
            client.search_movie(name)
        decoded = [qs(url)["query"][0] for url in http.urls()]
        self.assertEqual(decoded, names)
        for url in http.urls():
            self.assertNotIn(" ", url)
        stats = {
            "top-level folders": len(names),
            "with non-ASCII characters": sum(1 for n in names if any(ord(c) > 127 for c in n)),
            "with '&'": sum(1 for n in names if "&" in n),
            "with trailing space": sum(1 for n in names if n != n.rstrip()),
            "with no 4-digit year (19xx/20xx)": sum(
                1 for n in names if not re.search(r"(19|20)\d\d", n)),
            "longest name (chars)": max(len(n) for n in names),
        }
        print("\n[online] real listing: " + "; ".join(f"{k}: {v}" for k, v in stats.items()))


if __name__ == "__main__":
    unittest.main()
