"""Undo of an artwork or info-file run after a newer run renamed the movie folder.

The files the run made are no longer where it put them, so undo takes nothing out.
It must not note those entries as undone (they could then never be undone), must
exit nonzero and list the files it could not take out. Once the rename is put
back, undoing the run again takes the files out.
"""
import os
import unittest

from plexfixer import artwork, cli, nfo_write
from tests import test_artwork as art_t
from tests import test_nfo_write as nfo_t

OLD, NEW = "Heat (1995)", "Heat (1995) {imdb-tt0113277}"
OTHER = "Ronin (1998)"


def _undone_lines(journal):
    return [r for r in journal if r.get("type") == "undone"]


class ArtworkUndoAfterRenameTests(art_t.LibraryCase):
    def fetched(self):
        self.build([art_t.movie(OLD, missing=("poster", "fanart"))])
        code, events, _err, _out = self.fetch("--yes", http=art_t.FakeHttp(art_t.metahub_routes()))
        self.assertEqual(code, 0, events)
        return self.done(events)

    def test_undo_after_the_folder_was_renamed_is_not_marked_undone(self):
        done = self.fetched()
        run_dir, journal = done["run_dir"], done["journal"]
        self.assertEqual(self.listing(OLD), ["Heat (1995).mkv", "fanart.jpg", "poster.jpg"])
        os.rename(self.folder(OLD), self.folder(NEW))        # a newer tidy-up run

        code, events, _err, _out = self.run_cli("undo", run_dir, "--yes")
        self.assertNotEqual(code, 0, events)
        summary = self.done(events)["summary"]
        self.assertEqual(summary["moved"], 0)
        self.assertEqual(summary["failed"], 2)
        self.assertEqual(sorted(i["path"] for i in summary["failed_items"]),
                         [OLD + "/fanart.jpg", OLD + "/poster.jpg"])
        self.assertEqual(_undone_lines(self.journal(run_dir)), [])
        self.assertEqual(self.listing(NEW), ["Heat (1995).mkv", "fanart.jpg", "poster.jpg"])
        info = cli._artwork_run(run_dir, journal)
        self.assertFalse(info["undone"])
        self.assertEqual(info["undone_items"], 0)

        # Undo the rename, then this run again: now the files come out.
        os.rename(self.folder(NEW), self.folder(OLD))
        code, events, _err, _out = self.run_cli("undo", run_dir, "--yes")
        self.assertEqual(code, 0, events)
        summary = self.done(events)["summary"]
        self.assertEqual(summary["moved"], 2)
        self.assertEqual(summary["failed_items"], [])
        self.assertEqual(self.listing(OLD), ["Heat (1995).mkv"])
        self.assertTrue(cli._artwork_run(run_dir, journal)["undone"])

    def test_only_the_renamed_movie_stays_un_undone(self):
        self.build([art_t.movie(OLD, missing=("poster",)),
                    art_t.movie(OTHER, imdb="tt0122690", missing=("poster",))])
        code, events, _err, _out = self.fetch("--yes", http=art_t.FakeHttp(art_t.metahub_routes()))
        self.assertEqual(code, 0, events)
        done = self.done(events)
        os.rename(self.folder(OLD), self.folder(NEW))
        code, events, _err, _out = self.run_cli("undo", done["run_dir"], "--yes")
        self.assertEqual(code, artwork.EXIT_ERROR, events)
        self.assertEqual(self.done(events)["summary"]["moved"], 1)
        self.assertEqual(self.listing(OTHER), ["Ronin (1998).mkv"])
        info = cli._artwork_run(done["run_dir"], done["journal"])
        self.assertFalse(info["undone"])                    # "partly put back"
        self.assertEqual(info["undone_items"], 1)


class NfoUndoAfterRenameTests(nfo_t.LibraryCase):
    def test_undo_after_the_folder_was_renamed_is_not_marked_undone(self):
        self.build([nfo_t.movie(OLD)])
        _, events, _, _ = self.fetch()
        done = self.done(events)
        run_dir, journal = done["run_dir"], done["journal"]
        self.assertTrue(os.path.isfile(self.nfo_path(OLD)))
        os.rename(os.path.join(self.root, OLD), os.path.join(self.root, NEW))

        code, events, _, _ = nfo_t.run(["undo", run_dir, "--yes", "--json-progress"])
        self.assertNotEqual(code, 0, events)
        summary = self.done(events)["summary"]
        self.assertEqual(summary["moved"], 0)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual([i["path"] for i in summary["failed_items"]],
                         [OLD + "/" + OLD + ".nfo"])
        with open(journal, encoding="utf-8") as fh:
            lines = [nfo_t.json.loads(l) for l in fh if l.strip()]
        self.assertEqual(_undone_lines(lines), [])
        self.assertTrue(os.path.isfile(os.path.join(self.root, NEW, OLD + ".nfo")))
        self.assertFalse(cli._artwork_run(run_dir, journal)["undone"])

        os.rename(os.path.join(self.root, NEW), os.path.join(self.root, OLD))
        code, events, _, _ = nfo_t.run(["undo", run_dir, "--yes", "--json-progress"])
        self.assertEqual(code, 0, events)
        self.assertEqual(self.done(events)["summary"]["moved"], 1)
        self.assertFalse(os.path.exists(self.nfo_path(OLD)))
        self.assertTrue(os.path.isfile(os.path.join(run_dir, nfo_write.TAKEN_OUT_DIR, OLD,
                                                    OLD + ".nfo")))
        self.assertTrue(cli._artwork_run(run_dir, journal)["undone"])


if __name__ == "__main__":
    unittest.main()
