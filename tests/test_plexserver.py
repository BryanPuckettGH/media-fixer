"""Tests for plexfixer.plexserver. No real network: every PlexServer gets a fake http.

The fixtures in tests/fixtures/plexserver/ follow the documented Plex Media Server
answers (developer.plex.tv/pms, python-plexapi): GET /identity (MediaContainer with
machineIdentifier/version/claimed) and GET /library/sections (Directory per library
with key/type/title/agent/scanner/uuid/refreshing and Location children with path),
in JSON (Accept: application/json) and in the XML that older servers send.
No path in these tests is ever looked at on disk.
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from plexfixer import plexserver as ps

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures", "plexserver")
PROJECT = os.path.dirname(HERE)

TOKEN = "Zq8xTokenSecret_123"
MAC_MOVIES = "/Volumes/Media Drive/Media Library/Movies"
MAC_TV = "/Volumes/Media Drive/Media Library/TV Shows"


def fixture(name):
    with open(os.path.join(FIXTURES, name), "rb") as fh:
        return fh.read()


def sections_from(name):
    return ps.PlexServer("http://plex.test:32400", TOKEN, http=FakeHttp(sections=name)).sections()


class FakeHttp:
    """Records every request; answers /identity, /library/sections and section commands.

    ``sections`` may be a fixture name or a list of fixture names (one per call,
    the last one repeats). ``status`` overrides the answer for every request;
    ``error`` is raised for every request instead.
    """

    def __init__(self, sections="sections_mac.json", identity="identity.json",
                 status=None, body=b"", error=None, routes=None):
        self.sections = [sections] if isinstance(sections, str) else list(sections)
        self.identity = identity
        self.status = status
        self.body = body
        self.error = error
        self.routes = dict(routes or {})
        self.calls = []

    def __call__(self, method, url, headers, timeout, data=None):
        self.calls.append((method, url, dict(headers), timeout))
        if self.error is not None:
            raise self.error
        if self.status is not None:
            return self.status, self.body
        path = url.split("://", 1)[1].split("/", 1)[1]
        path = "/" + path
        for needle, answer in self.routes.items():
            if needle in url:
                return answer
        if path == "/identity":
            return 200, fixture(self.identity)
        if path == "/library/sections":
            name = self.sections.pop(0) if len(self.sections) > 1 else self.sections[0]
            return 200, fixture(name)
        if "/refresh" in path or path.endswith("/emptyTrash"):
            return 200, b""
        raise AssertionError("unexpected request: {} {}".format(method, url))

    def requests(self):
        return [(m, u) for m, u, _h, _t in self.calls]


class FakeClock:
    """Replaces plexserver._now/_sleep: sleeping moves the clock on."""

    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


def refreshing_json(key="1", refreshing=True, path=MAC_MOVIES, kind="movie"):
    return json.dumps({"MediaContainer": {"size": 1, "Directory": [
        {"key": key, "type": kind, "title": "Movies", "refreshing": refreshing,
         "Location": [{"id": 1, "path": path}]}]}}).encode("utf-8")


# ---------------------------------------------------------------------------
# answers
# ---------------------------------------------------------------------------

class ParseTests(unittest.TestCase):
    def test_identity_json(self):
        server = ps.PlexServer("http://127.0.0.1:32400", http=FakeHttp())
        self.assertEqual(server.identity(), {
            "url": "http://127.0.0.1:32400",
            "machine_identifier": "3f2a9c41d07e4b6c8e5a1b2c3d4e5f6a7b8c9d0e",
            "version": "1.41.3.9314-a0bfb8370", "claimed": True})

    def test_identity_xml_from_older_server(self):
        server = ps.PlexServer("http://127.0.0.1:32400", http=FakeHttp(identity="identity.xml"))
        ident = server.identity()
        self.assertEqual(ident["version"], "1.32.8.7639-fb6452ebf")
        self.assertFalse(ident["claimed"])

    def test_identity_of_something_that_is_not_plex(self):
        fake = FakeHttp(routes={"/identity": (200, b"<html><body>router login</body></html>")})
        with self.assertRaises(ps.PlexResponseError) as ctx:
            ps.PlexServer("http://192.168.1.1", http=fake).identity()
        self.assertIn("not like a Plex Media Server", str(ctx.exception))
        fake = FakeHttp(routes={"/identity": (404, b"not found")})
        with self.assertRaises(ps.PlexResponseError) as ctx:
            ps.PlexServer("http://192.168.1.1", http=fake).identity()
        self.assertIn("not a Plex Media Server", str(ctx.exception))

    def test_sections_json(self):
        secs = sections_from("sections_mac.json")
        self.assertEqual([(s.key, s.type, s.title) for s in secs],
                         [("1", "movie", "Movies"), ("2", "show", "TV Shows"),
                          ("3", "artist", "Music")])
        self.assertEqual(secs[0].locations, [MAC_MOVIES])
        self.assertEqual(secs[0].agent, "tv.plex.agents.movie")
        self.assertEqual(secs[0].scanner, "Plex Movie")
        self.assertFalse(secs[0].refreshing)
        self.assertEqual(secs[1].type_label, "TV shows")
        self.assertEqual(set(secs[0].to_dict()), {"key", "title", "type", "locations", "agent",
                                                  "scanner", "uuid", "refreshing"})

    def test_sections_xml_windows_server(self):
        secs = sections_from("sections_windows.xml")
        self.assertEqual([s.key for s in secs], ["4", "5"])
        self.assertEqual(secs[0].locations, ["D:\\Media Library\\Movies"])
        self.assertFalse(secs[0].refreshing)
        self.assertTrue(secs[1].refreshing)

    def test_sections_with_two_folders_and_none(self):
        self.assertEqual(sections_from("sections_nas.json")[0].locations,
                         ["/mnt/media/Movies", "/mnt/usb2/4K Movies"])
        self.assertEqual(sections_from("sections_empty.json"), [])

    def test_parse_container_rejects_garbage(self):
        for body in (b"", b"hello", b"[1, 2]", b"{\"x\": 1}", b"<html></html>", b"<a"):
            with self.assertRaises(ValueError, msg=body):
                ps.parse_container(body)

    def test_garbage_sections_answer_is_a_friendly_error(self):
        fake = FakeHttp(routes={"/library/sections": (200, b"{not json")})
        with self.assertRaises(ps.PlexResponseError) as ctx:
            ps.PlexServer("http://plex.test:32400", TOKEN, http=fake).sections()
        self.assertNotIn(TOKEN, str(ctx.exception))


# ---------------------------------------------------------------------------
# folder matching
# ---------------------------------------------------------------------------

class MatchTests(unittest.TestCase):
    def setUp(self):
        self.mac = sections_from("sections_mac.json")
        self.win = sections_from("sections_windows.xml")
        self.nas = sections_from("sections_nas.json")

    def test_exact_same_path(self):
        m = ps.match_folder(MAC_MOVIES, self.mac)
        self.assertEqual((m.key, m.how, m.server_path, m.is_root), ("1", "exact", MAC_MOVIES, True))

    def test_folder_inside_a_library(self):
        m = ps.match_folder(MAC_MOVIES + "/Alien (1979)", self.mac)
        self.assertEqual((m.key, m.how, m.is_root), ("1", "inside", False))
        self.assertEqual(m.server_path, MAC_MOVIES + "/Alien (1979)")

    def test_case_trailing_slash_and_unicode_form_do_not_matter(self):
        m = ps.match_folder("/volumes/MEDIA DRIVE/media library/movies/", self.mac)
        self.assertEqual((m.key, m.is_root), ("1", True))
        secs = [ps.Section("9", "Films", "movie", ["/Volumes/Media Drive/Cin\u00e9ma"])]
        m = ps.match_folder("/Volumes/Media Drive/Cine\u0301ma", secs)      # NFD, as macOS may give
        self.assertEqual((m.key, m.how), ("9", "exact"))

    def test_windows_server_matches_by_common_ending(self):
        m = ps.match_folder(MAC_MOVIES, self.win)
        self.assertEqual((m.key, m.how, m.common, m.is_root), ("4", "suffix", 2, True))
        self.assertEqual(m.server_path, "D:\\Media Library\\Movies")
        m = ps.match_folder(MAC_TV, self.win)
        self.assertEqual(m.key, "5")

    def test_windows_server_subfolder_gets_backslashes(self):
        m = ps.match_folder(MAC_MOVIES + "/Alien (1979)", self.win)
        self.assertEqual((m.key, m.how, m.is_root), ("4", "suffix", False))
        self.assertEqual(m.server_path, "D:\\Media Library\\Movies\\Alien (1979)")

    def test_nas_paths(self):
        m = ps.match_folder(MAC_TV, self.nas)              # "Media Library/TV Shows"
        self.assertEqual((m.key, m.how, m.common), ("12", "suffix", 2))
        self.assertEqual(m.server_path, "/share/Multimedia/Media Library/TV Shows")
        m = ps.match_folder("/Volumes/usb2/4K Movies", self.nas)     # second folder of a library
        self.assertEqual((m.key, m.location), ("11", "/mnt/usb2/4K Movies"))

    def test_only_the_folder_name_in_common_unique(self):
        m = ps.match_folder(MAC_MOVIES, self.nas)          # vs "/mnt/media/Movies"
        self.assertEqual((m.key, m.how, m.server_path, m.is_root),
                         ("11", "name", "/mnt/media/Movies", True))

    def test_name_match_needs_a_unique_library(self):
        secs = [ps.Section("1", "Movies A", "movie", ["/mnt/a/Movies"]),
                ps.Section("2", "Movies B", "movie", ["/mnt/b/Movies"])]
        with self.assertRaises(ps.AmbiguousSection) as ctx:
            ps.match_folder(MAC_MOVIES, secs)
        self.assertIn("Movies A", str(ctx.exception))
        self.assertEqual(ctx.exception.kind, "ambiguous")

    def test_equal_suffix_in_two_libraries_is_ambiguous(self):
        secs = [ps.Section("1", "A", "movie", ["/mnt/a/Media Library/Movies"]),
                ps.Section("2", "B", "movie", ["/mnt/b/Media Library/Movies"])]
        with self.assertRaises(ps.AmbiguousSection):
            ps.match_folder(MAC_MOVIES, secs)

    def test_same_library_twice_is_not_ambiguous(self):
        secs = [ps.Section("1", "A", "movie", ["/mnt/a/Media Library/Movies",
                                               "/mnt/b/Media Library/Movies"])]
        self.assertEqual(ps.match_folder(MAC_MOVIES, secs).key, "1")

    def test_longest_common_ending_wins(self):
        secs = [ps.Section("1", "Everything", "movie", ["/srv/Media Drive/Media Library"]),
                ps.Section("2", "Movies", "movie", ["/srv/Media Drive/Media Library/Movies"])]
        m = ps.match_folder(MAC_MOVIES, secs)
        self.assertEqual((m.key, m.common), ("2", 3))
        secs = [ps.Section("1", "Drive", "movie", ["/Volumes/Media Drive"]),
                ps.Section("2", "Movies", "movie", [MAC_MOVIES])]
        self.assertEqual(ps.match_folder(MAC_MOVIES + "/Heat (1995)", secs).key, "2")

    def test_a_parent_folder_that_is_a_library(self):
        secs = [ps.Section("7", "Storage", "movie", ["D:\\Media Library"])]
        # only "Media Library" in common -> 1 name, and not the folder's own name
        with self.assertRaises(ps.NoMatchingSection):
            ps.match_folder(MAC_MOVIES, secs)
        secs = [ps.Section("7", "Storage", "movie", ["/mnt/Media Drive/Media Library"])]
        m = ps.match_folder(MAC_MOVIES, secs)
        self.assertEqual((m.how, m.server_path, m.is_root),
                         ("suffix", "/mnt/Media Drive/Media Library/Movies", False))

    def test_no_match_lists_the_libraries(self):
        with self.assertRaises(ps.NoMatchingSection) as ctx:
            ps.match_folder("/Volumes/Other Drive/Documentaries", self.win)
        text = str(ctx.exception)
        self.assertIn("Documentaries", text)
        self.assertIn("D:\\Media Library\\Movies", text)
        self.assertEqual(ctx.exception.kind, "no_section")
        self.assertEqual(ctx.exception.exit_code, ps.EXIT_USAGE)

    def test_one_shared_folder_name_that_is_not_the_last_is_not_enough(self):
        with self.assertRaises(ps.NoMatchingSection):
            ps.match_folder("/Volumes/Media Drive/Media Library/Kids", self.win)

    def test_kind_limits_the_search(self):
        with self.assertRaises(ps.NoMatchingSection) as ctx:
            ps.match_folder(MAC_TV, self.mac, kind="movie")
        self.assertIn("movie libraries", str(ctx.exception))
        self.assertEqual(ps.match_folder(MAC_TV, self.mac, kind="show").key, "2")

    def test_no_libraries_at_all(self):
        with self.assertRaises(ps.NoMatchingSection) as ctx:
            ps.match_folder(MAC_MOVIES, [])
        self.assertIn("no libraries", str(ctx.exception))
        with self.assertRaises(ps.NoMatchingSection):
            ps.match_folder("", self.mac)

    def test_split_and_join(self):
        self.assertEqual(ps.split_path("D:\\A\\B\\"), ["D:", "A", "B"])
        self.assertEqual(ps.split_path("\\\\nas\\share\\Movies"), ["nas", "share", "Movies"])
        self.assertEqual(ps.split_path("/a/./b//c/"), ["a", "b", "c"])
        self.assertEqual(ps.server_join("D:\\", ["Movies"]), "D:\\Movies")
        self.assertEqual(ps.server_join("D:\\Media\\", ["A", "B"]), "D:\\Media\\A\\B")
        self.assertEqual(ps.server_join("/", ["Movies"]), "/Movies")
        self.assertEqual(ps.server_join("/mnt/m", []), "/mnt/m")

    def test_matching_never_touches_the_disk(self):
        with mock.patch("os.stat", side_effect=AssertionError("disk")), \
                mock.patch("os.path.exists", side_effect=AssertionError("disk")):
            ps.match_folder(MAC_MOVIES + "/Alien (1979)", self.win)


# ---------------------------------------------------------------------------
# requests
# ---------------------------------------------------------------------------

class RequestTests(unittest.TestCase):
    def server(self, fake=None, token=TOKEN):
        return ps.PlexServer("http://192.168.1.20:32400", token, http=fake or FakeHttp())

    def test_headers_and_token_only_in_header(self):
        fake = FakeHttp()
        server = self.server(fake)
        server.sections()
        server.refresh("1", path="/mnt/media/Movies/Alien (1979)")
        server.empty_trash("1")
        for method, url, headers, timeout in fake.calls:
            self.assertNotIn(TOKEN, url)
            self.assertEqual(headers["X-Plex-Token"], TOKEN)
            self.assertEqual(headers["X-Plex-Product"], "Plex Fixer")
            self.assertEqual(headers["Accept"], "application/json")
            self.assertTrue(headers["X-Plex-Client-Identifier"])
            self.assertEqual(timeout, ps.HTTP_TIMEOUT_S)
        ids = {self.server().client_id, self.server().client_id}
        self.assertEqual(len(ids), 1, "the client identifier must be stable")
        if len(socket.gethostname()) > 4:
            self.assertNotIn(socket.gethostname(), ids.pop())

    def test_identity_is_asked_without_the_token(self):
        fake = FakeHttp()
        self.server(fake).identity()
        method, url, headers, _t = fake.calls[0]
        self.assertEqual((method, url), ("GET", "http://192.168.1.20:32400/identity"))
        self.assertNotIn("X-Plex-Token", headers)

    def test_refresh_urls(self):
        fake = FakeHttp()
        server = self.server(fake)
        server.refresh("1")
        server.refresh("2", path="D:\\Media Library\\Movies\\Heat & Dust (1983)")
        server.refresh("3", force=True)
        self.assertEqual(fake.requests(), [
            ("GET", "http://192.168.1.20:32400/library/sections/1/refresh"),
            ("GET", "http://192.168.1.20:32400/library/sections/2/refresh?path="
                    "D%3A%5CMedia%20Library%5CMovies%5CHeat%20%26%20Dust%20%281983%29"),
            ("GET", "http://192.168.1.20:32400/library/sections/3/refresh?force=1")])

    def test_empty_trash_is_a_put(self):
        fake = FakeHttp()
        self.server(fake).empty_trash("12")
        self.assertEqual(fake.requests(),
                         [("PUT", "http://192.168.1.20:32400/library/sections/12/emptyTrash")])

    def test_401_and_403(self):
        with self.assertRaises(ps.PlexAuthError) as ctx:
            self.server(FakeHttp(status=401, body=fixture("unauthorized.html"))).sections()
        self.assertEqual((ctx.exception.kind, ctx.exception.exit_code), ("auth", ps.EXIT_AUTH))
        self.assertIn("token", str(ctx.exception))
        self.assertIn("View XML", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))
        with self.assertRaises(ps.PlexForbidden) as ctx:
            self.server(FakeHttp(status=403)).refresh("1")
        self.assertEqual(ctx.exception.kind, "forbidden")

    def test_other_statuses(self):
        with self.assertRaises(ps.PlexResponseError) as ctx:
            self.server(FakeHttp(status=404)).refresh("99")
        self.assertIn("99", str(ctx.exception))
        with self.assertRaises(ps.PlexResponseError) as ctx:
            self.server(FakeHttp(status=500)).sections()
        self.assertIn("500", str(ctx.exception))
        with self.assertRaises(ps.PlexResponseError) as ctx:
            self.server(FakeHttp(status=302)).sections()
        self.assertIn("redirect", str(ctx.exception))

    def test_network_problems_are_friendly(self):
        cases = [
            (urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
             "No Plex server answered"),
            (ConnectionRefusedError(61, "Connection refused"), "No Plex server answered"),
            (socket.timeout("timed out"), "did not answer within 15 seconds"),
            (urllib.error.URLError(socket.timeout("timed out")), "did not answer within"),
            (urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided")),
             "could not be found"),
            (OSError("weird failure"), "Could not reach the Plex server"),
        ]
        for error, words in cases:
            with self.assertRaises(ps.PlexUnreachable, msg=repr(error)) as ctx:
                self.server(FakeHttp(error=error)).sections()
            self.assertIn(words, str(ctx.exception))
            self.assertEqual(ctx.exception.exit_code, ps.EXIT_UNREACHABLE)

    def test_token_is_blanked_out_of_transport_errors(self):
        error = OSError("failed GET /library/sections?X-Plex-Token={} ({})".format(TOKEN, TOKEN))
        with self.assertRaises(ps.PlexUnreachable) as ctx:
            self.server(FakeHttp(error=error)).sections()
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertIn(ps.HIDDEN, str(ctx.exception))

    def test_missing_token(self):
        fake = FakeHttp()
        with self.assertRaises(ps.PlexNoToken) as ctx:
            self.server(fake, token=None).refresh("1")
        self.assertEqual(ctx.exception.kind, "no_token")
        self.assertEqual(fake.calls, [], "nothing is sent without a token")

    def test_repr_hides_the_token(self):
        self.assertNotIn(TOKEN, repr(self.server()))
        self.assertIn("token=set", repr(self.server()))


class TransportTests(unittest.TestCase):
    """The real urllib transport, with the opener mocked (no network)."""

    class _Resp:
        status = 200

        def __init__(self, body):
            self.body = body

        def read(self, limit=-1):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def test_success_sends_method_and_headers(self):
        seen = []

        def fake_open(req, timeout=None):
            seen.append((req.get_method(), req.full_url, dict(req.header_items()), timeout))
            return self._Resp(b"{}")
        with mock.patch.object(ps._OPENER, "open", fake_open):
            status, body = ps.urllib_http("PUT", "http://10.0.0.5:32400/x",
                                          {"X-Plex-Token": TOKEN}, 3.0)
        self.assertEqual((status, body), (200, b"{}"))
        method, url, headers, timeout = seen[0]
        self.assertEqual((method, url, timeout), ("PUT", "http://10.0.0.5:32400/x", 3.0))
        self.assertEqual(headers.get("X-plex-token"), TOKEN)

    def test_http_errors_become_a_status(self):
        def fake_open(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {},
                                         io.BytesIO(b"<html>401</html>"))
        with mock.patch.object(ps._OPENER, "open", fake_open):
            self.assertEqual(ps.urllib_http("GET", "http://h:32400/x", {}, 1.0),
                             (401, b"<html>401</html>"))

    def test_network_errors_are_raised_for_plexserver_to_explain(self):
        def fake_open(req, timeout=None):
            raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        with mock.patch.object(ps._OPENER, "open", fake_open):
            with self.assertRaises(urllib.error.URLError):
                ps.urllib_http("GET", "http://h:32400/x", {}, 1.0)
            with self.assertRaises(ps.PlexUnreachable):
                ps.PlexServer("http://h:32400", TOKEN).sections()

    def test_no_proxies_and_no_redirects(self):
        # ProxyHandler({}) replaces the default one (which reads the system proxy settings);
        # having no proxies, it registers no handler methods at all.
        self.assertFalse([h for h in ps._OPENER.handlers
                          if isinstance(h, urllib.request.ProxyHandler) and h.proxies])
        self.assertTrue([h for h in ps._OPENER.handlers if isinstance(h, ps._NoRedirect)])
        self.assertIsNone(ps._NoRedirect().redirect_request(None, None, 302, "Found", {},
                                                            "http://elsewhere/"))


class UrlTokenTests(unittest.TestCase):
    def test_addresses(self):
        cases = {
            "192.168.1.20": "http://192.168.1.20:32400",
            "  192.168.1.20:32401 ": "http://192.168.1.20:32401",
            "http://192.168.1.20:32400/": "http://192.168.1.20:32400",
            "HTTP://Plex.Local:32400/web/index.html#!/server/abc": "http://plex.local:32400",
            "https://plex.example.com": "https://plex.example.com",
            "\"10.0.0.5\"": "http://10.0.0.5:32400",
            "[::1]:32400": "http://[::1]:32400",
            "localhost": "http://localhost:32400",
        }
        for text, want in cases.items():
            self.assertEqual(ps.split_server_url(text), (want, None), text)

    def test_pasted_view_xml_address_gives_the_token(self):
        base, token = ps.split_server_url(
            "https://192-168-1-20.0a1b2c.plex.direct:32400/library/metadata/123"
            "?checkFiles=1&X-Plex-Token=AbC123xyz")
        self.assertEqual(base, "https://192-168-1-20.0a1b2c.plex.direct:32400")
        self.assertEqual(token, "AbC123xyz")
        server = ps.PlexServer("http://10.0.0.5:32400/?X-Plex-Token=AbC123xyz", http=FakeHttp())
        self.assertTrue(server.has_token)
        self.assertEqual(server.url, "http://10.0.0.5:32400")

    def test_bad_addresses(self):
        for text in ("", "   ", "ftp://nas.local", "http://", "http://host:notaport",
                     "https://app.plex.tv/desktop/#!/", "plex.tv"):
            with self.assertRaises(ps.PlexConfigError, msg=text):
                ps.split_server_url(text)
        with self.assertRaises(ps.PlexConfigError) as ctx:
            ps.split_server_url("ftp://nas.local/?X-Plex-Token=AbC123xyz")
        self.assertNotIn("AbC123xyz", str(ctx.exception))

    def test_clean_token(self):
        self.assertEqual(ps.clean_token("  'abc123' "), "abc123")
        self.assertEqual(ps.clean_token("X-Plex-Token=abc123"), "abc123")
        for value in (None, "", "   ", "...", "<your token>", "paste your token here",
                      "your token", "two words"):
            self.assertIsNone(ps.clean_token(value), value)

    def test_redact(self):
        text = "GET http://h/x?a=1&X-Plex-Token=zzz9&b=2 with {}".format(TOKEN)
        out = ps.redact(text, TOKEN)
        self.assertNotIn(TOKEN, out)
        self.assertNotIn("zzz9", out)
        self.assertIn("a=1", out)
        self.assertIn("b=2", out)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plexfixer-plexserver-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, folder, content, bom=False):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, ps.CONFIG_FILENAME), "w",
                  encoding="utf-8-sig" if bom else "utf-8") as fh:
            fh.write(content if isinstance(content, str) else json.dumps(content))

    def test_reads_plexfixer_home(self):
        self.write(self.tmp, {"plex_url": "http://10.0.0.5:32400", "plex_token": TOKEN,
                              "four_k": "keep-both"}, bom=True)
        cfg = ps.load_config(environ={"PLEXFIXER_HOME": self.tmp})
        self.assertEqual((cfg["plex_url"], cfg["plex_token"]), ("http://10.0.0.5:32400", TOKEN))
        self.assertEqual(cfg["path"], os.path.join(self.tmp, "config.local.json"))

    def test_environment_overrides_the_file_and_home_flag_wins(self):
        self.write(self.tmp, {"plex_url": "http://10.0.0.5:32400", "plex_token": "fileToken"})
        cfg = ps.load_config(environ={"PLEXFIXER_HOME": self.tmp,
                                      "PLEXFIXER_PLEX_URL": "http://10.0.0.9:32400",
                                      "PLEXFIXER_PLEX_TOKEN": "envToken"})
        self.assertEqual((cfg["plex_url"], cfg["plex_token"]),
                         ("http://10.0.0.9:32400", "envToken"))
        other = os.path.join(self.tmp, "other")
        self.write(other, {"plex_url": "http://10.0.0.7:32400"})
        cfg = ps.load_config(home=other, environ={"PLEXFIXER_HOME": self.tmp})
        self.assertEqual((cfg["plex_url"], cfg["plex_token"]), ("http://10.0.0.7:32400", None))

    def test_config_dir_env_when_home_is_not_set(self):
        self.write(self.tmp, {"plex_token": "cfgToken"})
        cfg = ps.load_config(environ={"PLEXFIXER_CONFIG_DIR": self.tmp})
        self.assertEqual(cfg["plex_token"], "cfgToken")

    def test_missing_file_and_placeholders(self):
        cfg = ps.load_config(environ={"PLEXFIXER_HOME": self.tmp})
        self.assertEqual((cfg["plex_url"], cfg["plex_token"]), (None, None))
        self.write(self.tmp, {"plex_url": "  ", "plex_token": "paste your token here"})
        cfg = ps.load_config(environ={"PLEXFIXER_HOME": self.tmp})
        self.assertEqual((cfg["plex_url"], cfg["plex_token"]), (None, None))

    def test_broken_files(self):
        self.write(self.tmp, "{\"plex_url\": \"http://x\",}")
        with self.assertRaises(ps.PlexConfigError) as ctx:
            ps.load_config(environ={"PLEXFIXER_HOME": self.tmp})
        self.assertIn("line 1", str(ctx.exception))
        self.write(self.tmp, "[1, 2]")
        with self.assertRaises(ps.PlexConfigError):
            ps.load_config(environ={"PLEXFIXER_HOME": self.tmp})


# ---------------------------------------------------------------------------
# waiting, refresh_folder, discovery
# ---------------------------------------------------------------------------

class ClockMixin:
    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        for name, fn in (("_now", self.clock.now), ("_sleep", self.clock.sleep)):
            patcher = mock.patch.object(ps, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)


class WaitTests(ClockMixin, unittest.TestCase):
    def server(self, answers):
        fake = FakeHttp(routes={})
        bodies = list(answers)

        def http(method, url, headers, timeout):
            fake.calls.append((method, url, dict(headers), timeout))
            return 200, bodies.pop(0) if len(bodies) > 1 else bodies[0]
        return ps.PlexServer("http://plex.test:32400", TOKEN, http=http), fake

    def test_waits_until_the_scan_has_finished(self):
        server, fake = self.server([refreshing_json(refreshing=False), refreshing_json(),
                                    refreshing_json(), refreshing_json(refreshing=False)])
        self.assertTrue(server.wait_for_refresh("1", timeout_s=60))
        self.assertEqual(len(fake.calls), 4)

    def test_a_scan_that_never_shows_counts_as_done(self):
        server, fake = self.server([refreshing_json(refreshing=False)])
        self.assertTrue(server.wait_for_refresh("1", timeout_s=60))
        self.assertLessEqual(sum(self.clock.slept), ps.START_GRACE_S + ps.POLL_INTERVAL_S)

    def test_timeout(self):
        server, _fake = self.server([refreshing_json()])
        self.assertFalse(server.wait_for_refresh("1", timeout_s=10))
        self.assertLessEqual(sum(self.clock.slept), 10 + ps.POLL_INTERVAL_S)

    def test_unknown_library(self):
        server, _fake = self.server([refreshing_json(key="1")])
        with self.assertRaises(ps.PlexResponseError):
            server.wait_for_refresh("77")


class RefreshFolderTests(ClockMixin, unittest.TestCase):
    def test_library_folder_means_whole_library(self):
        fake = FakeHttp(sections="sections_windows.xml")
        server = ps.PlexServer("http://192.168.1.20:32400", TOKEN, http=fake)
        result = server.refresh_folder(MAC_MOVIES)
        self.assertEqual(fake.requests()[-1],
                         ("GET", "http://192.168.1.20:32400/library/sections/4/refresh"))
        self.assertEqual((result["ok"], result["whole_library"], result["match"]),
                         (True, True, "suffix"))
        self.assertEqual(result["section"]["title"], "Films")
        self.assertIsNone(result["scan_finished"])
        self.assertFalse(result["trash_emptied"])
        self.assertIn("whole library", result["message"])
        json.dumps(result)

    def test_subfolders_become_partial_scans_in_server_paths(self):
        fake = FakeHttp(sections="sections_windows.xml")
        server = ps.PlexServer("http://192.168.1.20:32400", TOKEN, http=fake)
        result = server.refresh_folder(MAC_MOVIES, subfolders=[
            "Alien (1979)", MAC_MOVIES + "/Heat (1995)", "Alien (1979)/"])
        self.assertEqual(result["scanned"], ["D:\\Media Library\\Movies\\Alien (1979)",
                                             "D:\\Media Library\\Movies\\Heat (1995)"])
        self.assertEqual([u for m, u in fake.requests() if "refresh" in u], [
            "http://192.168.1.20:32400/library/sections/4/refresh?path="
            "D%3A%5CMedia%20Library%5CMovies%5CAlien%20%281979%29",
            "http://192.168.1.20:32400/library/sections/4/refresh?path="
            "D%3A%5CMedia%20Library%5CMovies%5CHeat%20%281995%29"])
        self.assertFalse(result["whole_library"])

    def test_a_folder_inside_the_library_is_a_partial_scan(self):
        fake = FakeHttp()
        server = ps.PlexServer("http://127.0.0.1:32400", TOKEN, http=fake)
        result = server.refresh_folder(MAC_MOVIES + "/Alien (1979)")
        self.assertEqual(result["scanned"], [MAC_MOVIES + "/Alien (1979)"])
        self.assertEqual(result["match"], "inside")

    def test_naming_the_library_folder_itself_scans_everything(self):
        fake = FakeHttp()
        server = ps.PlexServer("http://127.0.0.1:32400", TOKEN, http=fake)
        result = server.refresh_folder(MAC_MOVIES, subfolders=["Alien (1979)", MAC_MOVIES])
        self.assertTrue(result["whole_library"])
        self.assertEqual([u for m, u in fake.requests() if "refresh" in u],
                         ["http://127.0.0.1:32400/library/sections/1/refresh"])

    def test_bad_subfolders(self):
        server = ps.PlexServer("http://127.0.0.1:32400", TOKEN, http=FakeHttp())
        for sub in ("/Volumes/Other/Alien (1979)", "../TV Shows/Lost", "D:\\Elsewhere"):
            with self.assertRaises(ps.PlexConfigError, msg=sub):
                server.refresh_folder(MAC_MOVIES, subfolders=[sub])

    def test_too_many_folders_means_one_whole_scan(self):
        fake = FakeHttp()
        server = ps.PlexServer("http://127.0.0.1:32400", TOKEN, http=fake)
        subs = ["Movie {}".format(i) for i in range(ps.MAX_PARTIAL_SCANS + 1)]
        result = server.refresh_folder(MAC_MOVIES, subfolders=subs)
        self.assertTrue(result["whole_library"])
        self.assertEqual(len([u for m, u in fake.requests() if "refresh" in u]), 1)
        self.assertTrue(result["notes"])

    def test_empty_trash_only_after_the_scan_finished(self):
        fake = FakeHttp(sections=["sections_mac.json", "sections_mac.json"],
                        routes={})
        bodies = [fixture("sections_mac.json"), refreshing_json(), refreshing_json(),
                  refreshing_json(refreshing=False)]

        def http(method, url, headers, timeout):
            fake.calls.append((method, url, dict(headers), timeout))
            if url.endswith("/library/sections"):
                return 200, bodies.pop(0) if len(bodies) > 1 else bodies[0]
            return 200, b""
        server = ps.PlexServer("http://127.0.0.1:32400", TOKEN, http=http)
        result = server.refresh_folder(MAC_MOVIES, empty_trash=True)
        self.assertEqual(fake.requests(), [
            ("GET", "http://127.0.0.1:32400/library/sections"),
            ("GET", "http://127.0.0.1:32400/library/sections/1/refresh"),
            ("GET", "http://127.0.0.1:32400/library/sections"),
            ("GET", "http://127.0.0.1:32400/library/sections"),
            ("GET", "http://127.0.0.1:32400/library/sections"),
            ("PUT", "http://127.0.0.1:32400/library/sections/1/emptyTrash")])
        self.assertTrue(result["scan_finished"])
        self.assertTrue(result["trash_emptied"])
        self.assertIn("trash was emptied", result["message"])

    def test_trash_is_left_alone_when_the_scan_takes_too_long(self):
        bodies = [fixture("sections_mac.json"), refreshing_json()]
        calls = []

        def http(method, url, headers, timeout):
            calls.append((method, url))
            if url.endswith("/library/sections"):
                return 200, bodies.pop(0) if len(bodies) > 1 else bodies[0]
            return 200, b""
        server = ps.PlexServer("http://127.0.0.1:32400", TOKEN, http=http)
        result = server.refresh_folder(MAC_MOVIES, empty_trash=True, wait_s=20)
        self.assertNotIn("PUT", [m for m, _u in calls])
        self.assertFalse(result["trash_emptied"])
        self.assertFalse(result["scan_finished"])
        self.assertIn("not emptied", result["message"])

    def test_trash_is_left_alone_for_a_name_only_match(self):
        fake = FakeHttp(sections="sections_nas.json")
        server = ps.PlexServer("http://10.0.0.5:32400", TOKEN, http=fake)
        result = server.refresh_folder(MAC_MOVIES, empty_trash=True)
        self.assertEqual(result["match"], "name")
        self.assertNotIn("PUT", [m for m, _u in fake.requests()])
        self.assertFalse(result["trash_emptied"])
        self.assertIn("Empty Trash", result["message"])

    def test_wait_without_trash(self):
        bodies = [fixture("sections_mac.json"), refreshing_json(), refreshing_json(refreshing=False)]

        def http(method, url, headers, timeout):
            if url.endswith("/library/sections"):
                return 200, bodies.pop(0) if len(bodies) > 1 else bodies[0]
            return 200, b""
        server = ps.PlexServer("http://127.0.0.1:32400", TOKEN, http=http)
        result = server.refresh_folder(MAC_MOVIES, wait_s=30)
        self.assertTrue(result["scan_finished"])
        self.assertIn("Plex rescanned", result["message"])


class DiscoverTests(unittest.TestCase):
    def test_found(self):
        fake = FakeHttp()
        ident = ps.discover_local(http=fake)
        self.assertEqual(ident["url"], "http://127.0.0.1:32400")
        method, url, headers, timeout = fake.calls[0]
        self.assertEqual((method, url, timeout), ("GET", "http://127.0.0.1:32400/identity", 1.0))
        self.assertNotIn("X-Plex-Token", headers)

    def test_not_found_never_raises(self):
        for fake in (FakeHttp(error=ConnectionRefusedError(61, "refused")),
                     FakeHttp(error=socket.timeout("timed out")),
                     FakeHttp(status=404), FakeHttp(status=200, body=b"hello")):
            self.assertIsNone(ps.discover_local(http=fake))


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------

class CliTests(ClockMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp(prefix="plexfixer-plexserver-cli-")
        self.addCleanup(shutil.rmtree, self.home, True)

    def configure(self, **values):
        with open(os.path.join(self.home, "config.local.json"), "w", encoding="utf-8") as fh:
            json.dump(values, fh)

    def run_cli(self, *argv, http=None, environ=None):
        out, err = io.StringIO(), io.StringIO()
        env = {"PLEXFIXER_HOME": self.home}
        env.update(environ or {})
        code = ps.main(list(argv), http=http or FakeHttp(), environ=env, stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *argv, **kw):
        code, out, err = self.run_cli(*argv, "--json", **kw)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 1, out)
        return code, json.loads(lines[0]), err

    def test_check_with_token(self):
        self.configure(plex_url="http://192.168.1.20:32400", plex_token=TOKEN)
        code, data, _err = self.run_json("check")
        self.assertEqual(code, 0)
        self.assertEqual((data["ok"], data["token_set"], data["token_ok"], data["discovered"]),
                         (True, True, True, False))
        self.assertEqual(data["server"]["version"], "1.41.3.9314-a0bfb8370")
        self.assertEqual([s["key"] for s in data["sections"]], ["1", "2", "3"])
        self.assertNotIn(TOKEN, json.dumps(data))

    def test_check_without_token_still_finds_the_server(self):
        self.configure(plex_url="192.168.1.20")
        code, data, _err = self.run_json("check")
        self.assertEqual(code, 0)
        self.assertEqual((data["token_set"], data["token_ok"], data["url"]),
                         (False, None, "http://192.168.1.20:32400"))
        code, out, _err = self.run_cli("check")
        self.assertIn("No Plex token is set yet", out)

    def test_check_discovers_plex_on_this_mac(self):
        fake = FakeHttp()
        code, data, _err = self.run_json("check", http=fake)
        self.assertEqual(code, 0)
        self.assertTrue(data["discovered"])
        self.assertEqual(data["url"], "http://127.0.0.1:32400")
        self.assertEqual(fake.calls[0][1], "http://127.0.0.1:32400/identity")
        self.assertEqual(fake.calls[0][3], 1.0)

    def test_check_with_no_server_anywhere(self):
        code, data, _err = self.run_json(
            "check", http=FakeHttp(error=ConnectionRefusedError(61, "refused")))
        self.assertEqual((code, data["ok"], data["error"]), (ps.EXIT_UNREACHABLE, False, "no_server"))
        self.assertIn("no Plex server is running on this Mac", data["message"])

    def test_wrong_token_is_reported_with_the_server(self):
        fake = FakeHttp(routes={"/library/sections": (401, fixture("unauthorized.html"))})
        code, data, _err = self.run_json("check", "--url", "http://10.0.0.5:32400",
                                         "--token", TOKEN, http=fake)
        self.assertEqual((code, data["error"], data["token_ok"]), (ps.EXIT_AUTH, "auth", False))
        self.assertIn("did not accept the token", data["message"])
        self.assertEqual(data["server"]["machine_identifier"],
                         "3f2a9c41d07e4b6c8e5a1b2c3d4e5f6a7b8c9d0e")
        self.assertNotIn(TOKEN, json.dumps(data))
        code, out, err = self.run_cli("check", "--url", "http://10.0.0.5:32400",
                                      "--token", TOKEN, http=fake)
        self.assertEqual(code, ps.EXIT_AUTH)
        self.assertNotIn(TOKEN, out + err)
        self.assertIn("did not accept the token", err)

    def test_unreachable_configured_server(self):
        self.configure(plex_url="http://10.0.0.5:32400", plex_token=TOKEN)
        code, data, _err = self.run_json(
            "sections", http=FakeHttp(error=urllib.error.URLError(socket.timeout("timed out"))))
        self.assertEqual((code, data["error"]), (ps.EXIT_UNREACHABLE, "not_found"))

    def test_sections_text_and_json(self):
        self.configure(plex_url="http://10.0.0.5:32400", plex_token=TOKEN)
        code, out, err = self.run_cli("sections", http=FakeHttp(sections="sections_windows.xml"))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Films (movies): D:\\Media Library\\Movies", out)
        code, data, _err = self.run_json("sections", http=FakeHttp(sections="sections_nas.json"))
        self.assertEqual([s["title"] for s in data["sections"]], ["Movies", "TV", "Photos"])

    def test_refresh_json(self):
        self.configure(plex_url="http://10.0.0.5:32400")
        fake = FakeHttp(sections="sections_windows.xml")
        code, data, _err = self.run_json("refresh", MAC_MOVIES, "--path", "Alien (1979)",
                                         "--type", "movie", http=fake,
                                         environ={"PLEXFIXER_PLEX_TOKEN": TOKEN})
        self.assertEqual(code, 0)
        self.assertEqual((data["command"], data["section"]["key"], data["match"]),
                         ("refresh", "4", "suffix"))
        self.assertEqual(data["scanned"], ["D:\\Media Library\\Movies\\Alien (1979)"])
        self.assertEqual(fake.calls[-1][2]["X-Plex-Token"], TOKEN)

    def test_refresh_with_empty_trash(self):
        self.configure(plex_url="http://10.0.0.5:32400", plex_token=TOKEN)
        fake = FakeHttp()
        code, data, _err = self.run_json("refresh", MAC_TV, "--empty-trash", http=fake)
        self.assertEqual(code, 0)
        self.assertTrue(data["trash_emptied"])
        self.assertEqual(fake.requests()[-1],
                         ("PUT", "http://10.0.0.5:32400/library/sections/2/emptyTrash"))
        code, out, _err = self.run_cli("refresh", MAC_TV, http=FakeHttp())
        self.assertIn("Plex is rescanning the whole library in \"TV Shows\".", out)

    def test_refresh_folder_not_in_plex(self):
        self.configure(plex_url="http://10.0.0.5:32400", plex_token=TOKEN)
        code, data, _err = self.run_json("refresh", "/Volumes/Other/Home Videos")
        self.assertEqual((code, data["error"]), (ps.EXIT_USAGE, "no_section"))
        code, out, err = self.run_cli("refresh", "/Volumes/Other/Home Videos")
        self.assertEqual(out, "")
        self.assertIn("None of your Plex libraries uses this folder", err)

    def test_refresh_without_token(self):
        self.configure(plex_url="http://10.0.0.5:32400")
        fake = FakeHttp()
        code, data, _err = self.run_json("refresh", MAC_MOVIES, http=fake)
        self.assertEqual((code, data["error"]), (ps.EXIT_USAGE, "no_token"))
        self.assertEqual(fake.calls, [])

    def test_broken_config_is_a_usage_error(self):
        with open(os.path.join(self.home, "config.local.json"), "w") as fh:
            fh.write("{oops")
        code, data, _err = self.run_json("check")
        self.assertEqual((code, data["error"]), (ps.EXIT_USAGE, "config"))

    def test_bad_options(self):
        # main() reports a bad option itself and returns EXIT_USAGE (it never raises SystemExit).
        fake = FakeHttp()
        code, out, err = self.run_cli("refresh", http=fake)
        self.assertEqual((code, out), (ps.EXIT_USAGE, ""))
        self.assertIn("Problem:", err)
        code, out, err = self.run_cli("refresh", MAC_MOVIES, "--wait", "soon", http=fake)
        self.assertEqual(code, ps.EXIT_USAGE)
        self.assertIn("number of seconds", err)
        code, data, _err = self.run_json("refresh", MAC_MOVIES, "--wait", "soon", http=fake)
        self.assertEqual((code, data["ok"], data["error"]), (ps.EXIT_USAGE, False, "usage"))
        self.assertEqual(fake.calls, [], "nothing is sent after a bad option")

    def test_unexpected_errors_are_caught_and_redacted(self):
        def http(method, url, headers, timeout):
            raise RuntimeError("kaboom " + TOKEN)
        code, data, _err = self.run_json("sections", "--url", "10.0.0.5", "--token", TOKEN,
                                         http=http)
        self.assertEqual((code, data["error"]), (ps.EXIT_UNEXPECTED, "unexpected"))
        self.assertNotIn(TOKEN, data["message"])

    def test_help_runs_as_a_module(self):
        env = dict(os.environ, PYTHONPATH=PROJECT, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, "-B", "-m", "plexfixer.plexserver", "--help"],
                              cwd=PROJECT, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("refresh", proc.stdout)
        self.assertIn("Exit codes", proc.stdout)



# ---------------------------------------------------------------------------
# token from the environment, and real HTTP against local stub servers
# ---------------------------------------------------------------------------

KEY = "JfKeySecret_9876"
KODI_PASSWORD = "kodiPass word!"


class StubServer:
    """A tiny HTTP server on 127.0.0.1 (a free port) that records every request.

    ``routes`` maps "METHOD /path" to (status, body bytes, content type). Unknown
    requests get 404. ``stop()`` shuts it down and closes the socket; tests call it
    through addCleanup, so no server outlives its test.
    """

    def __init__(self, routes):
        import http.server
        import threading
        self.routes = dict(routes)
        self.requests = []
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                stub.requests.append({"method": self.command, "path": self.path,
                                      "headers": dict(self.headers.items()), "body": body})
                route = stub.routes.get("{} {}".format(self.command, self.path.split("?")[0]))
                status, data, ctype = route if route else (404, b"not found", "text/plain")
                if callable(data):
                    data = data(body)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = _answer

            def log_message(self, *args):  # keep the test output quiet
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = "http://127.0.0.1:{}".format(self.httpd.server_address[1])
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def paths(self):
        return ["{} {}".format(r["method"], r["path"]) for r in self.requests]


def _json_bytes(obj):
    return json.dumps(obj).encode("utf-8")


JELLYFIN_INFO = _json_bytes({"ServerName": "Den", "Version": "10.9.11", "ProductName": "Jellyfin Server",
                             "Id": "a1b2c3d4e5f6"})
JELLYFIN_FOLDERS = _json_bytes([
    {"Name": "Movies", "CollectionType": "movies", "ItemId": "f137a2dd21bbc1b99aa5c0f6bf02a805",
     "Locations": ["/media/Media Library/Movies"]},
    {"Name": "Shows", "CollectionType": "tvshows", "ItemId": "a656b907eb3a73532e40e44b968d0225",
     "Locations": ["/media/Media Library/TV Shows"]}])


class StubTestCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp(prefix="plexfixer-plexserver-stub-")
        self.addCleanup(shutil.rmtree, self.home, True)

    def stub(self, routes):
        server = StubServer(routes)
        self.addCleanup(server.stop)
        return server

    def run_json(self, *argv, environ=None, http=None):
        out, err = io.StringIO(), io.StringIO()
        env = {"PLEXFIXER_HOME": self.home}
        env.update(environ or {})
        code = ps.main(list(argv) + ["--json"], http=http, environ=env, stdout=out, stderr=err)
        lines = out.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1, out.getvalue())
        self.assertEqual(err.getvalue(), "")
        return code, json.loads(lines[0]), out.getvalue() + err.getvalue()


class TokenFromEnvironmentTests(StubTestCase):
    def test_environment_token_is_preferred_over_the_flag(self):
        fake = FakeHttp()
        code, data, text = self.run_json(
            "refresh", MAC_MOVIES, "--url", "http://10.0.0.5:32400", "--token", "flagToken1",
            http=fake, environ={"PLEXFIXER_PLEX_TOKEN": TOKEN})
        self.assertEqual(code, 0)
        self.assertEqual({h.get("X-Plex-Token") for _m, _u, h, _t in fake.calls[1:]}, {TOKEN})
        self.assertNotIn(TOKEN, text)

    def test_flag_is_used_when_the_environment_has_none(self):
        fake = FakeHttp()
        code, _data, _text = self.run_json(
            "refresh", MAC_MOVIES, "--url", "http://10.0.0.5:32400", "--token", "flagToken1",
            http=fake, environ={"PLEXFIXER_PLEX_TOKEN": "  "})
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls[-1][2]["X-Plex-Token"], "flagToken1")

    def test_environment_token_wins_over_config_file(self):
        with open(os.path.join(self.home, "config.local.json"), "w") as fh:
            json.dump({"plex_url": "http://10.0.0.5:32400", "plex_token": "fileToken"}, fh)
        fake = FakeHttp()
        code, data, _text = self.run_json("check", http=fake,
                                          environ={"PLEXFIXER_PLEX_TOKEN": TOKEN})
        self.assertEqual((code, data["token_ok"], data["server_kind"]), (0, True, "plex"))
        self.assertEqual(fake.calls[-1][2]["X-Plex-Token"], TOKEN)

    def test_unknown_server_kind_is_a_usage_error(self):
        fake = FakeHttp()
        code, data, _text = self.run_json("check", "--server", "tivo", http=fake)
        self.assertEqual((code, data["error"]), (ps.EXIT_USAGE, "usage"))
        self.assertEqual(fake.calls, [])
        with self.assertRaises(ps.PlexConfigError):
            ps.make_server("tivo", "http://h")


class PlexStubTests(StubTestCase):
    def routes(self):
        return {"GET /identity": (200, fixture("identity.json"), "application/json"),
                "GET /library/sections": (200, fixture("sections_mac.json"), "application/json"),
                "GET /library/sections/1/refresh": (200, b"", "text/plain"),
                "PUT /library/sections/1/emptyTrash": (200, b"", "text/plain")}

    def test_refresh_over_real_http(self):
        stub = self.stub(self.routes())
        code, data, text = self.run_json("refresh", MAC_MOVIES, "--path", "Alien (1979)",
                                         "--url", stub.url,
                                         environ={"PLEXFIXER_PLEX_TOKEN": TOKEN})
        self.assertEqual(code, 0, data)
        self.assertEqual(stub.paths(), [
            "GET /library/sections",
            "GET /library/sections/1/refresh?path=%2FVolumes%2FMedia%20Drive%2FMedia%20Library"
            "%2FMovies%2FAlien%20%281979%29"])
        for req in stub.requests:
            self.assertEqual(req["headers"].get("X-Plex-Token"), TOKEN)
            self.assertNotIn(TOKEN, req["path"])
        self.assertNotIn(TOKEN, text)

    def test_check_and_401_over_real_http(self):
        routes = self.routes()
        routes["GET /library/sections"] = (401, fixture("unauthorized.html"), "text/html")
        stub = self.stub(routes)
        code, data, text = self.run_json("check", "--url", stub.url,
                                         environ={"PLEXFIXER_PLEX_TOKEN": TOKEN})
        self.assertEqual((code, data["error"], data["token_ok"]), (ps.EXIT_AUTH, "auth", False))
        self.assertNotIn(TOKEN, text)

    def test_nothing_answering(self):
        stub = self.stub({})
        url = stub.url
        stub.stop()           # the port is closed now: connection refused
        code, data, _text = self.run_json("sections", "--url", url,
                                          environ={"PLEXFIXER_PLEX_TOKEN": TOKEN})
        self.assertEqual((code, data["error"]), (ps.EXIT_UNREACHABLE, "not_found"))


class EmbyStubTests(StubTestCase):
    kind = "jellyfin"
    name = "Jellyfin"

    def routes(self, refresh_status=204):
        return {"GET /System/Info/Public": (200, JELLYFIN_INFO, "application/json"),
                "GET /Library/VirtualFolders": (200, JELLYFIN_FOLDERS, "application/json"),
                "POST /Library/Refresh": (refresh_status, b"", "text/plain")}

    def env(self, key=KEY):
        return {"PLEXFIXER_MEDIASERVER_KEY": key} if key else {}

    def test_check(self):
        stub = self.stub(self.routes())
        code, data, text = self.run_json("check", "--server", self.kind, "--url", stub.url,
                                         environ=self.env())
        self.assertEqual(code, 0, data)
        self.assertEqual((data["server_kind"], data["server_name"], data["token_ok"]),
                         (self.kind, self.name, True))
        self.assertEqual(data["server"]["version"], "10.9.11")
        self.assertEqual([s["type"] for s in data["sections"]], ["movie", "show"])
        self.assertNotIn("X-Emby-Token", stub.requests[0]["headers"], "identity needs no key")
        self.assertEqual(stub.requests[1]["headers"].get("X-Emby-Token"), KEY)
        self.assertNotIn(KEY, text)

    def test_refresh_posts_library_refresh_with_the_key_header(self):
        stub = self.stub(self.routes())
        code, data, text = self.run_json("refresh", MAC_MOVIES, "--server", self.kind,
                                         "--url", stub.url, "--type", "movie", "--path", "X (2001)",
                                         "--empty-trash", environ=self.env())
        self.assertEqual(code, 0, data)
        self.assertEqual(stub.paths(), ["GET /Library/VirtualFolders", "POST /Library/Refresh"])
        post = stub.requests[-1]
        self.assertEqual(post["headers"].get("X-Emby-Token"), KEY)
        self.assertNotIn(KEY, post["path"])
        self.assertEqual((data["whole_library"], data["trash_emptied"], data["section"]["title"]),
                         (True, False, "Movies"))
        self.assertIn("rescanning", data["message"])
        self.assertIn("cannot rescan single folders", data["message"])
        self.assertNotIn(KEY, text)

    def test_refresh_folder_in_no_library_still_rescans(self):
        stub = self.stub(self.routes())
        code, data, _text = self.run_json("refresh", "/Volumes/Other/Home Videos", "--server",
                                          self.kind, "--url", stub.url, environ=self.env())
        self.assertEqual(code, 0, data)
        self.assertIn("POST /Library/Refresh", stub.paths())
        self.assertIn("rescans all of its libraries anyway", data["message"])

    def test_no_key_sends_nothing_that_needs_one(self):
        stub = self.stub(self.routes())
        code, data, _text = self.run_json("refresh", MAC_MOVIES, "--server", self.kind,
                                          "--url", stub.url, environ=self.env(None))
        self.assertEqual((code, data["error"]), (ps.EXIT_USAGE, "no_token"))
        self.assertEqual(stub.requests, [])
        code, data, _text = self.run_json("check", "--server", self.kind, "--url", stub.url)
        self.assertEqual((code, data["token_set"], data["token_ok"]), (0, False, None))
        self.assertIn("no API key", data["message"])

    def test_wrong_key(self):
        routes = self.routes()
        routes["GET /Library/VirtualFolders"] = (401, b"", "text/plain")
        routes["POST /Library/Refresh"] = (401, b"", "text/plain")
        stub = self.stub(routes)
        code, data, text = self.run_json("refresh", MAC_MOVIES, "--server", self.kind,
                                         "--url", stub.url, environ=self.env())
        self.assertEqual((code, data["error"]), (ps.EXIT_AUTH, "auth"))
        self.assertIn("did not accept the API key", data["message"])
        self.assertNotIn(KEY, text)
        code, data, text = self.run_json("check", "--server", self.kind, "--url", stub.url,
                                         environ=self.env())
        self.assertEqual((code, data["token_ok"], data["server_kind"]),
                         (ps.EXIT_AUTH, False, self.kind))

    def test_server_error_is_reported(self):
        stub = self.stub(self.routes(refresh_status=500))
        code, data, _text = self.run_json("refresh", MAC_MOVIES, "--server", self.kind,
                                          "--url", stub.url, environ=self.env())
        self.assertEqual((code, data["error"]), (ps.EXIT_PLEX, "bad_response"))
        self.assertIn("HTTP 500", data["message"])

    def test_not_this_kind_of_server(self):
        stub = self.stub({})
        code, data, _text = self.run_json("check", "--server", self.kind, "--url", stub.url,
                                          environ=self.env())
        self.assertEqual((code, data["error"]), (ps.EXIT_PLEX, "bad_response"))
        self.assertIn("not a {} server".format(self.name), data["message"])

    def test_default_port_and_discovery_without_address(self):
        self.assertEqual(ps.make_server(self.kind, "192.168.1.30").url, "http://192.168.1.30:8096")
        fake = FakeHttp(error=ConnectionRefusedError(61, "refused"))
        code, data, _text = self.run_json("check", "--server", self.kind, http=fake,
                                          environ=self.env())
        self.assertEqual((code, data["error"]), (ps.EXIT_UNREACHABLE, "no_server"))
        self.assertEqual(fake.calls[0][1], "http://127.0.0.1:8096/System/Info/Public")
        self.assertEqual(fake.calls[0][3], 1.0)

    def test_address_from_the_environment(self):
        stub = self.stub(self.routes())
        env = self.env()
        env["PLEXFIXER_MEDIASERVER_URL"] = stub.url
        code, data, _text = self.run_json("sections", "--server", self.kind, environ=env)
        self.assertEqual(code, 0, data)
        self.assertEqual([s["title"] for s in data["sections"]], ["Movies", "Shows"])

    def test_key_from_flag_when_environment_has_none(self):
        stub = self.stub(self.routes())
        code, _data, text = self.run_json("check", "--server", self.kind, "--url", stub.url,
                                          "--token", KEY)
        self.assertEqual(code, 0)
        self.assertEqual(stub.requests[-1]["headers"].get("X-Emby-Token"), KEY)
        self.assertNotIn(KEY, text)


class EmbyKindStubTests(EmbyStubTests):
    kind = "emby"
    name = "Emby"


def kodi_answer(results):
    """A JSON-RPC handler: ``results`` maps method -> result (or {"error": ...})."""
    def handle(body):
        req = json.loads(body.decode("utf-8"))
        answer = results.get(req["method"], {"error": {"code": -32601, "message": "Method not found."}})
        if isinstance(answer, dict) and set(answer) == {"error"}:
            return _json_bytes({"jsonrpc": "2.0", "id": req["id"], "error": answer["error"]})
        return _json_bytes({"jsonrpc": "2.0", "id": req["id"], "result": answer})
    return handle


KODI_RESULTS = {
    "JSONRPC.Ping": "pong",
    "Application.GetProperties": {"name": "Kodi", "version": {"major": 21, "minor": 1}},
    "Files.GetSources": {"sources": [{"file": "smb://nas/Media Library/Movies/", "label": "Movies"},
                                     {"file": "/storage/TV Shows/", "label": "TV"}]},
    "VideoLibrary.Scan": "OK",
}


class KodiStubTests(StubTestCase):
    def methods(self, stub):
        return [json.loads(r["body"].decode("utf-8"))["method"] for r in stub.requests]

    def test_check(self):
        stub = self.stub({"POST /jsonrpc": (200, kodi_answer(KODI_RESULTS), "application/json")})
        code, data, _text = self.run_json("check", "--server", "kodi", "--url", stub.url)
        self.assertEqual(code, 0, data)
        self.assertEqual((data["server_kind"], data["server"]["version"]), ("kodi", "21.1"))
        self.assertEqual([s["title"] for s in data["sections"]], ["Movies", "TV"])
        self.assertEqual(self.methods(stub),
                         ["JSONRPC.Ping", "Application.GetProperties", "Files.GetSources"])
        self.assertNotIn("Authorization", stub.requests[0]["headers"])

    def test_refresh_runs_video_library_scan_with_login(self):
        stub = self.stub({"POST /jsonrpc": (200, kodi_answer(KODI_RESULTS), "application/json")})
        env = {"PLEXFIXER_KODI_USER": "kodi", "PLEXFIXER_KODI_PASSWORD": KODI_PASSWORD}
        code, data, text = self.run_json("refresh", MAC_MOVIES, "--server", "kodi",
                                         "--url", stub.url, environ=env)
        self.assertEqual(code, 0, data)
        scan = json.loads(stub.requests[-1]["body"].decode("utf-8"))
        self.assertEqual((scan["jsonrpc"], scan["method"], scan["params"]),
                         ("2.0", "VideoLibrary.Scan", {"showdialogs": False}))
        import base64
        expected = "Basic " + base64.b64encode(
            ("kodi:" + KODI_PASSWORD).encode("utf-8")).decode("ascii")
        self.assertEqual(stub.requests[-1]["headers"].get("Authorization"), expected)
        self.assertEqual(stub.requests[-1]["headers"].get("Content-Type"), "application/json")
        self.assertIn("Kodi is rescanning", data["message"])
        self.assertNotIn(KODI_PASSWORD, text)

    def test_login_refused(self):
        stub = self.stub({"POST /jsonrpc": (401, b"", "text/plain")})
        env = {"PLEXFIXER_KODI_USER": "kodi", "PLEXFIXER_KODI_PASSWORD": KODI_PASSWORD}
        code, data, text = self.run_json("refresh", MAC_MOVIES, "--server", "kodi",
                                         "--url", stub.url, environ=env)
        self.assertEqual((code, data["error"]), (ps.EXIT_AUTH, "auth"))
        self.assertIn("user name and password", data["message"])
        self.assertNotIn(KODI_PASSWORD, text)

    def test_json_rpc_error(self):
        results = dict(KODI_RESULTS)
        results["VideoLibrary.Scan"] = {"error": {"code": -32100, "message": "Failed to execute"}}
        stub = self.stub({"POST /jsonrpc": (200, kodi_answer(results), "application/json")})
        code, data, _text = self.run_json("refresh", MAC_MOVIES, "--server", "kodi",
                                          "--url", stub.url)
        self.assertEqual((code, data["error"]), (ps.EXIT_PLEX, "bad_response"))
        self.assertIn("Failed to execute", data["message"])

    def test_not_kodi(self):
        stub = self.stub({})
        code, data, _text = self.run_json("check", "--server", "kodi", "--url", stub.url)
        self.assertEqual((code, data["error"]), (ps.EXIT_PLEX, "bad_response"))
        self.assertIn("not Kodi", data["message"])
        self.assertEqual(ps.make_server("kodi", "10.0.0.8").url, "http://10.0.0.8:8080")

    def test_password_is_redacted_from_errors(self):
        server = ps.KodiServer("http://10.0.0.8:8080", "kodi", KODI_PASSWORD,
                               http=FakeHttp(error=OSError("boom " + KODI_PASSWORD)))
        with self.assertRaises(ps.PlexUnreachable) as ctx:
            server.refresh_all()
        self.assertNotIn(KODI_PASSWORD, str(ctx.exception))
        self.assertNotIn(KODI_PASSWORD, repr(server))


if __name__ == "__main__":
    unittest.main()
