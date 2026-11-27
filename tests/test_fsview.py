import os
import tempfile
import unittest

from plexfixer.fsview import ListingFS, RealFS, join_rel

HERE = os.path.dirname(os.path.abspath(__file__))
REAL_LISTING = os.path.join(HERE, "fixtures", "private", "real_listing.tsv")


class ListingFSTests(unittest.TestCase):
    def test_tree_from_rows(self):
        fs = ListingFS([
            ("A (2000)/A (2000).mkv", 10, 1.0),
            ("A (2000)/poster.jpg", 2, 1.0),
            ("Coll /B (2001)/B.mp4", 5, 1.0),
            ("Empty/", -1, 0),
        ])
        names = [e.name for e in fs.listdir("")]
        self.assertEqual(names, ["A (2000)", "Coll ", "Empty"])
        self.assertTrue(all(e.is_dir for e in fs.listdir("")))
        self.assertEqual([e.name for e in fs.listdir("Coll /B (2001)")], ["B.mp4"])
        self.assertEqual(fs.listdir("Empty"), [])
        with self.assertRaises(FileNotFoundError):
            fs.listdir("nope")

    def test_real_listing_loads(self):
        if not os.path.exists(REAL_LISTING):
            self.skipTest("private real listing not present")
        fs = ListingFS.from_tsv(REAL_LISTING)
        top = fs.listdir("")
        self.assertGreater(len(top), 1000)
        self.assertIn("Harry Potter ", [e.name for e in top])


class RealFSTests(unittest.TestCase):
    def test_lists_and_reads_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "M (1999)"))
            with open(os.path.join(tmp, "M (1999)", "m.nfo"), "wb") as fh:
                fh.write(b"<movie/>")
            before = sorted(os.walk(tmp))
            fs = RealFS(tmp)
            self.assertEqual([e.name for e in fs.listdir("")], ["M (1999)"])
            self.assertEqual(fs.read_bytes(join_rel("M (1999)", "m.nfo")), b"<movie/>")
            self.assertEqual(sorted(os.walk(tmp)), before)
            self.assertFalse(hasattr(fs, "write_bytes"))


if __name__ == "__main__":
    unittest.main()
