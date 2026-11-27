"""Tests for plexfixer.nfo (unittest only; run from the project folder).

Uses the real tinyMediaManager NFOs in tests/fixtures/nfo/ plus crafted bytes.
"""
import codecs
import os
import random
import time
import unittest

from plexfixer.models import NfoInfo
from plexfixer.nfo import decode_nfo_bytes, normalize_edition, parse_nfo, parse_runtime

HERE = os.path.dirname(os.path.abspath(__file__))
NFO_DIR = os.path.join(HERE, "fixtures", "nfo")
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")

# file -> (title, year, imdb, tmdb, set name, set tmdb id, runtime, edition)
EXPECTED = {
    "12.Angry.Men.1957.2160p.4K.BluRay.x265.10bit.AAC5.1-_YTS.MX_.nfo":
        ("12 Angry Men", 1957, "tt0050083", 389, None, None, 97, None),
    "Alien_(1979)_1080p.nfo":
        ("Alien", 1979, "tt0078748", 348, "Alien Collection", 8091, 117, None),
    "Deadpool_2_Super_Duper_Cut_(2018)_1080p.nfo":
        ("Deadpool 2", 2018, "tt5463162", 383498, "Deadpool Collection", 448150, 120, None),
    "Harry.Potter.And.The.Deathly.Hallows.Part.1.2010.2160p.4K.BluRay.x265.10bit.HDR.AAC5.1-_YTS.MX_.nfo":
        ("Harry Potter and the Deathly Hallows: Part 1", 2010, "tt0926084", 12444,
         "Harry Potter Collection", 1241, 146, None),
    "Kung_Fu_Panda_3_(2016)_720p.nfo":
        ("Kung Fu Panda 3", 2016, "tt2267968", 140300, "Kung Fu Panda Collection", 77816, 95, None),
    "Top_Gun_-_Maverick_-_IMAX_(2022)_2160p.nfo":
        ("Top Gun: Maverick", 2022, "tt1745960", 361743, "Top Gun Collection", 531330, 131, "IMAX"),
}

KFP3 = "Kung_Fu_Panda_3_(2016)_720p.nfo"
DEADPOOL = "Deadpool_2_Super_Duper_Cut_(2018)_1080p.nfo"


def fixture_bytes(name):
    with open(os.path.join(NFO_DIR, name), "rb") as fh:
        return fh.read()


def summary(info):
    return (info.title, info.year, info.imdb_id, info.tmdb_id, info.set_name,
            info.set_tmdb_id, info.runtime_min, info.edition)


class RealNfoTests(unittest.TestCase):
    def test_fixture_folder_matches_table(self):
        self.assertEqual(sorted(f for f in os.listdir(NFO_DIR) if f.endswith(".nfo")),
                         sorted(EXPECTED))

    def test_every_real_nfo(self):
        for name, expected in sorted(EXPECTED.items()):
            with self.subTest(name=name):
                info = parse_nfo(fixture_bytes(name), "Movie/" + name)
                self.assertIsInstance(info, NfoInfo)
                self.assertEqual(summary(info), expected)
                self.assertIsNone(info.error)
                self.assertEqual(info.relpath, "Movie/" + name)
                self.assertEqual(info.original_title, expected[0])

    def test_actor_tmdbids_are_ignored(self):
        info = parse_nfo(fixture_bytes(DEADPOOL), "d.nfo")
        self.assertEqual(info.tmdb_id, 383498)
        # an NFO whose only <tmdbid> tags belong to actors has no tmdb id
        data = (b"<movie><title>X</title><actor><name>A</name><tmdbid>10859</tmdbid></actor>"
                b"<crew><name>B</name><tmdbid>58656</tmdbid></crew></movie>")
        self.assertIsNone(parse_nfo(data, "x.nfo").tmdb_id)
        # ... also when the XML is damaged and the lenient reader is used
        broken = data.replace(b"</movie>", b"<plot>Fish & chips</plot></movie>")
        info = parse_nfo(broken, "x.nfo")
        self.assertIsNotNone(info.error)
        self.assertIsNone(info.tmdb_id)
        self.assertEqual(info.title, "X")

    def test_truncated_real_nfos_still_give_ids(self):
        # cut each file in the middle of the cast list: XML is broken, ids come first
        for name, expected in sorted(EXPECTED.items()):
            data = fixture_bytes(name)
            for frac in (0.3, 0.6, 0.9):
                with self.subTest(name=name, frac=frac):
                    info = parse_nfo(data[: int(len(data) * frac)], name)
                    self.assertIn("damaged XML", info.error or "")
                    self.assertEqual(summary(info)[:7], expected[:7])

    def test_bom_and_utf16(self):
        data = fixture_bytes(KFP3)
        for label, raw in (("utf-8 bom", codecs.BOM_UTF8 + data),
                           ("utf-16 bom", data.decode("utf-8").encode("utf-16")),
                           ("utf-16-le no bom", data.decode("utf-8").encode("utf-16-le")),
                           ("utf-16-be no bom", data.decode("utf-8").encode("utf-16-be"))):
            with self.subTest(label):
                info = parse_nfo(raw, "k.nfo")
                self.assertEqual(summary(info), EXPECTED[KFP3])
                self.assertIsNone(info.error)

    def test_combination_nfo_with_url_after_xml(self):
        data = fixture_bytes(KFP3) + b"\r\nhttps://www.imdb.com/title/tt2267968/\r\n"
        info = parse_nfo(data, "k.nfo")
        self.assertIsNone(info.error)
        self.assertEqual(summary(info), EXPECTED[KFP3])


class CraftedNfoTests(unittest.TestCase):
    def test_latin1_bytes(self):
        body = "<movie><title>Amélie</title><year>2001</year></movie>"
        for decl in ("", '<?xml version="1.0" encoding="ISO-8859-1"?>\n',
                     '<?xml version="1.0" encoding="UTF-8"?>\n'):  # last one lies
            with self.subTest(decl=decl):
                info = parse_nfo((decl + body).encode("latin-1"), "a.nfo")
                self.assertEqual(info.title, "Amélie")
                self.assertEqual(info.year, 2001)

    def test_cp1252_quotes(self):
        info = parse_nfo(b"<movie><title>Ocean\x92s Eleven</title></movie>", "o.nfo")
        self.assertEqual(info.title, "Ocean’s Eleven")

    def test_decode_prefers_utf8(self):
        text, enc = decode_nfo_bytes("<movie><title>Pokémon</title></movie>".encode("utf-8"))
        self.assertEqual(enc, "utf-8")
        self.assertIn("Pokémon", text)

    def test_malformed_xml_falls_back(self):
        data = (b'<?xml version="1.0"?>\n<movie>\n  <title>Fast & Furious</title>\n'
                b"  <year>2009</year>\n  <uniqueid type=\"imdb\" default=\"true\">tt1013752</uniqueid>\n"
                b"  <uniqueid type='tmdb'>13804</uniqueid>\n  <set><name>Fast &amp; Furious Collection</name>"
                b"\n  <runtime>107</runtime>\n  <actor><name>Vin</name><tmdbid>12835</tmdbid>\n")
        info = parse_nfo(data, "f.nfo")
        self.assertIn("damaged XML", info.error)
        self.assertEqual(info.title, "Fast & Furious")
        self.assertEqual(info.year, 2009)
        self.assertEqual(info.imdb_id, "tt1013752")
        self.assertEqual(info.tmdb_id, 13804)
        self.assertEqual(info.set_name, "Fast & Furious Collection")

    def test_truncated_inside_a_value_ignores_the_partial_value(self):
        info = parse_nfo(b"<movie><title>Kung Fu Pan", "k.nfo")
        self.assertIsNone(info.title)
        self.assertIsNotNone(info.error)
        info = parse_nfo(b"<movie><id>tt2267968</id><title>Kung Fu Pan", "k.nfo")
        self.assertEqual(info.imdb_id, "tt2267968")

    def test_missing_close_tags_between_actors(self):
        data = (b"<movie><title>A</title><actor><name>X</name><tmdbid>5</tmdbid>"
                b"<actor><name>Y</name><tmdbid>6</tmdbid></actor><tmdbid>777</tmdbid>"
                b"<plot>a < b</plot></movie>")
        info = parse_nfo(data, "a.nfo")
        self.assertIsNotNone(info.error)
        self.assertEqual(info.tmdb_id, 777)

    def test_url_only_nfo(self):
        info = parse_nfo(b"https://www.imdb.com/title/tt0111161/\n", "s.nfo")
        self.assertEqual(info.imdb_id, "tt0111161")
        self.assertIsNone(info.error)
        info = parse_nfo(b"http://www.imdb.com/title/TT0111161", "s.nfo")
        self.assertEqual(info.imdb_id, "tt0111161")
        info = parse_nfo(b"https://www.themoviedb.org/movie/278-the-shawshank-redemption", "s.nfo")
        self.assertEqual(info.tmdb_id, 278)
        self.assertIsNone(info.imdb_id)

    def test_scene_release_text_nfo(self):
        art = bytes(range(0xB0, 0xE0)) * 3
        data = (art + b"\r\n  RELEASE: Some.Movie.2004.DVDRip.XviD-GRP\r\n"
                b"  IMDB...: http://www.imdb.com/title/tt0367882/  rated 7.1\r\n" + art)
        info = parse_nfo(data, "grp.nfo")
        self.assertEqual(info.imdb_id, "tt0367882")
        self.assertIsNone(info.title)
        nothing = parse_nfo(art + b"\r\n Greetings to all friends \r\n", "grp.nfo")
        self.assertIsNone(nothing.imdb_id)
        self.assertIn("no movie details", nothing.error)

    def test_empty_and_blank(self):
        for raw in (b"", b"   \r\n\t", codecs.BOM_UTF8, b"\x00\x00"):
            with self.subTest(raw=raw):
                info = parse_nfo(raw, "e.nfo")
                self.assertEqual(info.error, "empty file")
                self.assertEqual(summary(info), (None,) * 8)
                self.assertEqual(info.relpath, "e.nfo")

    def test_old_style_set(self):
        info = parse_nfo(b"<movie><title>A</title><set>Old Style Collection</set></movie>", "a.nfo")
        self.assertEqual(info.set_name, "Old Style Collection")
        info = parse_nfo(b"<movie><title>A</title><set/></movie>", "a.nfo")
        self.assertIsNone(info.set_name)
        info = parse_nfo(b'<movie><set tmdbcolid="77816"><name>Kung Fu Panda Collection</name>'
                         b"</set></movie>", "a.nfo")
        self.assertEqual((info.set_name, info.set_tmdb_id), ("Kung Fu Panda Collection", 77816))

    def test_premiered_without_year(self):
        info = parse_nfo(b"<movie><title>K</title><premiered>2016-01-29</premiered></movie>", "k.nfo")
        self.assertEqual(info.year, 2016)
        info = parse_nfo(b"<movie><year>0</year><premiered>2016-01-29</premiered></movie>", "k.nfo")
        self.assertEqual(info.year, 2016)
        info = parse_nfo(b"<movie><year>banana</year></movie>", "k.nfo")
        self.assertIsNone(info.year)

    def test_id_forms(self):
        cases = [
            (b"<movie><imdbid>tt0133093</imdbid><tmdbid>603</tmdbid></movie>", ("tt0133093", 603)),
            (b"<movie><id>tt0133093</id></movie>", ("tt0133093", None)),
            (b"<movie><id>603</id></movie>", (None, None)),          # numeric <id> is not trusted
            (b'<movie><id moviedb="tmdb">603</id></movie>', (None, 603)),
            (b'<movie><uniqueid type="IMDB">TT0133093</uniqueid><uniqueid type="TMDB">603'
             b"</uniqueid></movie>", ("tt0133093", 603)),
            (b'<movie><uniqueid type="imdb" default="false">tt0000001</uniqueid>'
             b'<uniqueid type="imdb" default="true">tt0133093</uniqueid></movie>', ("tt0133093", None)),
            (b"<movie><tmdbid>0</tmdbid><imdbid></imdbid></movie>", (None, None)),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                info = parse_nfo(data, "m.nfo")
                self.assertEqual((info.imdb_id, info.tmdb_id), expected)
                self.assertIsNone(info.error)

    def test_editions(self):
        self.assertIsNone(parse_nfo(b"<movie><edition>NONE</edition></movie>", "e").edition)
        self.assertEqual(parse_nfo(b"<movie><edition>DIRECTORS_CUT</edition></movie>", "e").edition,
                         "Director's Cut")
        self.assertEqual(normalize_edition("IMAX"), "IMAX")
        self.assertEqual(normalize_edition("EXTENDED_EDITION"), "Extended Edition")
        self.assertEqual(normalize_edition("UNRATED"), "Unrated")
        self.assertEqual(normalize_edition("Super Duper Cut"), "Super Duper Cut")
        self.assertEqual(normalize_edition("  Black and   Chrome "), "Black and Chrome")
        self.assertIsNone(normalize_edition("Theatrical"))
        self.assertIsNone(normalize_edition("THEATRICAL_EDITION"))
        self.assertIsNone(normalize_edition(""))
        self.assertIsNone(normalize_edition(None))

    def test_runtime_forms(self):
        for raw, expected in (("95", 95), (" 95 min", 95), ("1h 35m", 95), ("2h", 120),
                              ("1:35:00", 95), ("5694", 95), ("0", None), ("", None),
                              ("n/a", None), (None, None)):
            with self.subTest(raw=raw):
                self.assertEqual(parse_runtime(raw), expected)

    def test_entities_and_cdata(self):
        info = parse_nfo(b"<movie><title>Fast &amp; Furious</title></movie>", "f.nfo")
        self.assertEqual(info.title, "Fast & Furious")
        info = parse_nfo(b"<movie><title><![CDATA[Tom & Jerry]]></title></movie>", "t.nfo")
        self.assertEqual(info.title, "Tom & Jerry")

    def test_not_a_movie_nfo(self):
        info = parse_nfo(b"<tvshow><title>Lost</title><uniqueid type='tmdb'>4607</uniqueid></tvshow>",
                         "tvshow.nfo")
        self.assertIn("not a movie nfo", info.error)
        self.assertEqual(info.tmdb_id, 4607)

    def test_entity_bomb_is_harmless(self):
        lol = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">' + b"".join(
            b'<!ENTITY lol%d "%s">' % (i, (b"&lol%d;" % (i - 1)) * 10 if i > 1 else b"&lol;" * 10)
            for i in range(1, 10)) + b"]><movie><title>&lol9;</title><id>tt0000002</id></movie>"
        start = time.monotonic()
        info = parse_nfo(lol, "bomb.nfo")
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertEqual(info.imdb_id, "tt0000002")
        self.assertLess(len(info.title or ""), 100)


class NeverRaisesTests(unittest.TestCase):
    def test_random_bytes(self):
        rng = random.Random(20261107)
        for _ in range(300):
            raw = bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 400)))
            info = parse_nfo(raw, "r.nfo")
            self.assertIsInstance(info, NfoInfo)

    def test_random_xml_soup(self):
        rng = random.Random(7)
        pieces = [b"<movie>", b"</movie>", b"<actor>", b"</actor>", b"<tmdbid>", b"</tmdbid>",
                  b"<set>", b"</set>", b"<name>", b"</name>", b"<!--", b"-->", b"<![CDATA[", b"]]>",
                  b"tt0123456", b"123", b"&amp;", b"&", b"<", b">", b"/>", b"\x00", b"\xff\xfe",
                  b'<uniqueid type="tmdb">', b"</uniqueid>", b"<?xml ?>", b"\r\n"]
        for _ in range(300):
            raw = b"".join(rng.choice(pieces) for _ in range(rng.randint(0, 60)))
            self.assertIsInstance(parse_nfo(raw, "soup.nfo"), NfoInfo)

    def test_mutated_real_nfos(self):
        rng = random.Random(42)
        for name in sorted(EXPECTED):
            data = bytearray(fixture_bytes(name))
            for _ in range(15):
                mutated = bytearray(data[: rng.randint(0, len(data))])
                for _ in range(rng.randint(0, 20)):
                    if mutated:
                        mutated[rng.randrange(len(mutated))] = rng.getrandbits(8)
                self.assertIsInstance(parse_nfo(bytes(mutated), name), NfoInfo)

    def test_odd_inputs(self):
        for raw in (None, 123, "<movie><title>Str input</title></movie>", bytearray(b"<movie/>"),
                    memoryview(b"<movie><year>1999</year></movie>")):
            with self.subTest(raw=type(raw).__name__):
                self.assertIsInstance(parse_nfo(raw, "odd.nfo"), NfoInfo)  # type: ignore[arg-type]
        self.assertEqual(parse_nfo("<movie><title>Str input</title></movie>", "s").title,  # type: ignore[arg-type]
                         "Str input")

    def test_pathological_input_is_fast(self):
        start = time.monotonic()
        parse_nfo(b"<movie>" + b"<actor><tmdbid>1" * 50000, "big.nfo")
        parse_nfo(b"<movie>" + b"<!--" * 100000 + b"<title>x</title>", "big.nfo")
        parse_nfo(b"<movie><a" + b" x" * 300000, "big.nfo")
        self.assertLess(time.monotonic() - start, 10.0)


class RealListingStatsTests(unittest.TestCase):
    def test_nfo_files_in_real_listing(self):
        if not os.path.exists(REAL_LISTING):
            self.skipTest("private real listing not present")
        count, largest, folders = 0, 0, set()
        with open(REAL_LISTING, encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                relpath, size, _mtime = line.rstrip("\n").rsplit("\t", 2)
                if relpath.lower().endswith(".nfo") and not relpath.startswith(".deletedByTMM/"):
                    count += 1
                    largest = max(largest, int(size))
                    folders.add(relpath.rsplit("/", 1)[0] if "/" in relpath else "")
        print(f"\n[real listing] {count} .nfo files (outside .deletedByTMM) in {len(folders)} "
              f"folders; largest {largest / 1024:.0f} KB (scan reads up to 2 MB)")
        self.assertGreater(count, 1000)


if __name__ == "__main__":
    unittest.main()
