"""Regression tests for the Plex naming audit fixes in organize.py (audit of 26 Nov 2026).

H1  A Plex match id already in a name ("{imdb-tt0372784}", "{tmdb-272}") is kept, with
    any id_tag choice; the default never adds one from the movie info alone.
H3a A movie folder that already has its tidy name keeps it when other units sit inside
    it or share it ("Memento (2000)/Bonus/Interview.mkv", badly named trailers): no " (2)".
M1  The text in "{edition-...}" is at most 32 characters (Plex's limit), cut at a word
    boundary.
M2  An "{edition-...}" tag already in a name keeps its spelling when it is the edition
    the tidy writes anyway. Whether a movie gets a tag at all is unchanged (Theatrical,
    Remastered and an edition the title already holds still get none).
M6  A picture Plex can show (jpg, jpeg, png, tbn) beats a bigger one it cannot (webp, gif).

The libraries are the audit's fixture lists (build_and_run.py next to the audit report),
copied here. They run in memory: fsview.ListingFS -> scan -> identify -> decide ->
organize.plan_layout; nothing on disk is read or written. Every plan goes through
test_organize.check_plan (the planner's invariants). Round trips apply a whole plan to
the listing in memory, scan the result again and check that the second plan moves nothing.

Run: python3 -B -m unittest tests.test_naming_fixes_organize -v
"""
from __future__ import annotations

import re
import unittest
from typing import Dict, List, Optional, Sequence, Tuple

from plexfixer import decide, identify, organize, scan
from plexfixer.fsview import ListingFS
from plexfixer.models import DuplicateGroup, Member, Settings
from plexfixer.organize import EDITION_MAX_CHARS, movie_folder_name
from tests import test_organize as to

GB = 1024 ** 3
MB = 1024 ** 2
V = 4 * GB       # a normal movie
V4K = 20 * GB    # a 4K movie
X = 120 * MB     # an extra
SRT = b"1\n00:00:01,000 --> 00:00:02,000\nHello\n\n"


def nfo(title: str, year: int, imdb: Optional[str] = None, tmdb: Optional[str] = None,
        edition: Optional[str] = None) -> bytes:
    """A small Kodi / tinyMediaManager style .nfo, like the audit's."""
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', "<movie>",
             "  <title>{}</title>".format(title.replace("&", "&amp;")),
             "  <year>{}</year>".format(year)]
    if imdb:
        parts.append('  <uniqueid type="imdb" default="true">{}</uniqueid>'.format(imdb))
    if tmdb:
        parts.append('  <uniqueid type="tmdb">{}</uniqueid>'.format(tmdb))
    if edition:
        parts.append("  <edition>{}</edition>".format(edition))
    parts.append("</movie>")
    return ("\n".join(parts) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# The audit's fixture libraries (copied from its build_and_run.py)
# ---------------------------------------------------------------------------

LIBS: Dict[str, List[Tuple[str, object]]] = {
    # Plex's own documented examples: an already tidy library plans no step at all.
    "rt_basic": [
        ("Avatar (2009)/Avatar (2009).mkv", V),
        ("Batman Begins (2005)/Batman Begins (2005).mp4", V),
        ("Batman Begins (2005)/Batman Begins (2005).en.srt", SRT),
        ("Batman Begins (2005)/poster.jpg", 300 * 1024),
    ],
    "rt_imdb": [
        ("Batman Begins (2005) {imdb-tt0372784}/Batman Begins (2005) {imdb-tt0372784}.mp4", V),
    ],
    "rt_tmdb": [
        ("Batman Begins (2005) {tmdb-272}/Batman Begins (2005) {tmdb-272}.mp4", V),
    ],
    "rt_editions_folders": [
        ("Blade Runner (1982)/Blade Runner (1982).mp4", V),
        ("Blade Runner (1982) {edition-Director's Cut}/Blade Runner (1982) {edition-Director's Cut}.mp4",
         V + 1),
        ("Blade Runner (1982) {edition-Final Cut}/Blade Runner (1982) {edition-Final Cut}.mkv", V + 2),
    ],
    "rt_split": [
        ("The Dark Knight (2008)/The Dark Knight (2008) - pt1.mp4", V),
        ("The Dark Knight (2008)/The Dark Knight (2008) - pt2.mp4", V),
    ],
    "rt_extras_inline": [
        ("Avatar (2009)/Avatar (2009).mkv", V),
        ("Avatar (2009)/Arrival-scene.mp4", X),
        ("Avatar (2009)/Bar Fight-deleted.mp4", X),
        ("Avatar (2009)/Performance Capture-behindthescenes.mkv", X),
        ("Avatar (2009)/Sigourney Weaver-interview.mp4", X),
        ("Avatar (2009)/Stephen Lang-interview.mp4", X),
        ("Avatar (2009)/Teaser Trailer-trailer.mp4", X),
        ("Avatar (2009)/Theatrical Trailer #1-trailer.mp4", X),
        ("Avatar (2009)/Theatrical Trailer #2-trailer.avi", X),
    ],
    "rt_extras_dirs": [
        ("Avatar (2009)/Avatar (2009).mkv", V),
        ("Avatar (2009)/Behind The Scenes/Performance Capture.mkv", X),
        ("Avatar (2009)/Deleted Scenes/Bar Fight.mp4", X),
        ("Avatar (2009)/Deleted Scenes/Lost Sister.mkv", X),
        ("Avatar (2009)/Interviews/Sigourney Weaver.mp4", X),
        ("Avatar (2009)/Interviews/Stephen Lang.mp4", X),
        ("Avatar (2009)/Scenes/Arrival.mp4", X),
        ("Avatar (2009)/Trailers/Teaser Trailer.mp4", X),
        ("Avatar (2009)/Trailers/Theatrical Trailer #1.mp4", X),
        ("Avatar (2009)/Trailers/Theatrical Trailer #2.mp4", X),
        ("Avatar (2009)/Shorts/Short One.mp4", X),
        ("Avatar (2009)/Featurettes/Making Pandora.mp4", X),
        ("Avatar (2009)/Other/Gag Reel.mp4", X),
    ],
    # Tricky real-world cases.
    "t_titles_ids": [   # the id-tagged part of the audit's t_titles
        ("Heat (1995) {imdb-tt0113277}/Heat (1995) {imdb-tt0113277}.mkv", V),
        ("Up (2009) {tmdb-14160}/Up (2009) {tmdb-14160}.mkv", V),
        ("Face Off (1997)/Face.Off.1997.mkv", V),
        ("Face Off (1997)/Face.Off.1997.nfo", nfo("Face/Off", 1997, tmdb="754")),
        ("Con (2010)/Con (2010).mkv", V),
    ],
    "t_editions": [
        ("Blade.Runner.1982.Directors.Cut.1080p.BluRay.x264-GRP/"
         "Blade.Runner.1982.Directors.Cut.1080p.BluRay.x264-GRP.mkv", V),
        ("Blade Runner (1982) {edition-Theatrical}/Blade Runner (1982) {edition-Theatrical}.mkv", V + 5),
        ("Blade Runner (1982)/Blade Runner (1982).mkv", V + 9),
        ("Aliens.1986.Special.Edition.2160p.UHD.BluRay.x265/"
         "Aliens.1986.Special.Edition.2160p.UHD.BluRay.x265.mkv", V4K),
        ("The Lord of the Rings - The Fellowship of the Ring (2001) {edition-Extended 20th Anniversary "
         "Collectors Cut}/The Lord of the Rings - The Fellowship of the Ring (2001) {edition-Extended "
         "20th Anniversary Collectors Cut}.mkv", V),
        ("Kingdom of Heaven (2005) {edition-Director's Cut Roadshow Version}/Kingdom of Heaven (2005).mkv", V),
        ("Apocalypse Now (1979) {edition-The Final Cut 40th Anniversary Edition}/Apocalypse Now (1979).mkv", V),
        ("Star Wars (1977) {edition-Despecialized Fan Restoration v2.7}/Star Wars (1977).mkv", V),
        ("Brazil (1985) {edition-Love Conquers All}/Brazil (1985) {edition-Love Conquers All}.mkv", V),
        ("Avatar (2009) {edition-3D}/Avatar (2009) {edition-3D}.mkv", V),
        ("Avatar (2009)/Avatar (2009).mkv", V),
    ],
    "t_extras": [
        ("Inception (2010)/Inception (2010).mkv", V),
        ("Inception (2010)/Extras/Gag Reel.mkv", X),
        ("Inception (2010)/Featurette/Dreams.mkv", X),
        ("Inception (2010)/Trailer/Trailer 1.mp4", X),
        ("Inception (2010)/Specials/Making Of.mkv", X),
        ("Inception (2010)/Deleted/Scene 1.mkv", X),
        ("Inception (2010)/Behind the Scenes/BTS.mkv", X),
        ("Inception (2010)/Inception-trailer.mp4", X),
        ("Inception (2010)/Inception - trailer.mp4", X),
        ("Inception (2010)/Inception-Trailer2.mp4", X),
        ("Inception (2010)/Inception (2010)-featurette.mkv", X),
        ("Interstellar (2014)/Interstellar.2014.1080p.BluRay.mkv", V),
        ("Interstellar (2014)/Featurettes/Science.mkv", X),
        ("Interstellar (2014)/Interstellar.2014.1080p.BluRay-sample.mkv", 30 * MB),
    ],
    "t_more": [
        ("Blade Runner (1982) {edition-Theatrical}/Blade Runner (1982) {edition-Theatrical}.mkv", V),
        ("Blade Runner (1982) {edition-Final Cut}/Blade Runner (1982) {edition-Final Cut}.mkv", V + 3),
        ("Jaws (1975) {edition-Remastered}/Jaws (1975) {edition-Remastered}.mkv", V),
        ("Aliens (1986) {edition-Special Edition}/Aliens (1986) {edition-Special Edition}.mkv", V),
        ("Amadeus (1984) {edition-Director's Cut}/Amadeus (1984).mkv", V),
        ("Heat (1995)/Heat (1995).mkv", V),
        ("Heat (1995)/poster.jpg", 300 * 1024),
        ("Heat (1995)/poster.webp", 900 * 1024),
        ("Heat (1995)/fanart.gif", 900 * 1024),
        ("Heat (1995)/fanart.jpg", 500 * 1024),
        ("Ronin (1998)/Ronin (1998).mkv", V),
        ("Ronin (1998)/poster.jpg", 300 * 1024),
        ("Ronin (1998)/folder.jpg", 200 * 1024),
        ("Ronin (1998)/cover.jpg", 100 * 1024),
        ("Ronin (1998)/Ronin (1998)-poster.jpg", 400 * 1024),
        ("Ronin (1998)/Ronin (1998)-fanart.jpg", 400 * 1024),
        ("Ronin (1998)/banner.jpg", 100 * 1024),
        ("Ronin (1998)/disc.png", 100 * 1024),
        ("Ronin (1998)/movie.tbn", 100 * 1024),
        ("Memento (2000)/Memento (2000).mkv", V),
        ("Memento (2000)/Extras/Gag Reel.mkv", X),
        ("Memento (2000)/Bonus/Interview.mkv", X),
        ("Memento (2000)/Featurette/Making Of.mkv", X),
        ("Gladiator (2000)/Gladiator (2000) {edition-Extended}.mkv", V),
        ("Titanic.1997.1080p.BluRay.mkv", V),
        ("Titanic.1997.1080p.BluRay.en.srt", SRT),
        ("Titanic.1997.1080p.BluRay-fanart.jpg", 500 * 1024),
        ("Spartacus (1960)/Spartacus (1960) - dvd1.mkv", V),
        ("Spartacus (1960)/Spartacus (1960) - dvd2.mkv", V),
        ("The Bonus Round (2015)/The Bonus Round (2015).mkv", V),
    ],
}
ALREADY_TIDY = ("rt_basic", "rt_imdb", "rt_tmdb", "rt_editions_folders", "rt_split",
                "rt_extras_inline", "rt_extras_dirs")
ID_CHOICES = (Settings(), Settings(id_tag="imdb"), Settings(id_tag="tmdb"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

Files = Sequence[Tuple[str, object]]


def listing(files: Files) -> Tuple[List[tuple], Dict[str, bytes]]:
    """ListingFS rows (relpath, size, mtime) and .nfo contents for a fixture list."""
    rows, contents = [], {}
    for rel, spec in files:
        if isinstance(spec, bytes):
            rows.append((rel, len(spec), 0.0))
            contents[rel] = spec
        else:
            rows.append((rel, int(spec), 0.0))
    return rows, contents


def plan_rows(tc: unittest.TestCase, rows, contents, settings: Optional[Settings] = None):
    """scan -> identify -> decide -> plan_layout on an in-memory listing, invariants checked."""
    settings = settings or Settings()
    fs = ListingFS(rows, root="/test/Movies", contents=contents)
    result = scan.scan_library(fs, settings)
    ids = identify.identify_units(result.units)
    groups, flags = decide.decide(result.units, ids, settings)
    plan = organize.plan_layout(result, ids, groups, flags, settings)
    to.check_plan(tc, result, ids, groups, flags, settings, plan)
    return plan


def plan_files(tc: unittest.TestCase, files: Files, settings: Optional[Settings] = None):
    rows, contents = listing(files)
    return plan_rows(tc, rows, contents, settings)


def apply_in_memory(rows, contents, ops):
    """The listing after every step of a plan (review steps too)."""
    files = {r[0]: r for r in rows}
    data = dict(contents)
    for op in ops:
        if op.op == "to_holding":
            for path in [p for p in files if p == op.src or p.startswith(op.src + "/")]:
                del files[path]
                data.pop(path, None)
        elif op.op == "move":
            _old, size, mtime = files.pop(op.src)
            files[op.dst] = (op.dst, size, mtime)
            if op.src in data:
                data[op.dst] = data.pop(op.src)
    return list(files.values()), data


def second_plan_steps(tc: unittest.TestCase, files: Files, settings: Optional[Settings] = None):
    """Steps a second plan still wants after the first plan was carried out in full."""
    rows, contents = listing(files)
    _layout, ops, _c = plan_rows(tc, rows, contents, settings)
    rows2, contents2 = apply_in_memory(rows, contents, ops)
    _layout2, ops2, _c2 = plan_rows(tc, rows2, contents2, settings)
    return [o for o in ops2 if o.op in ("move", "mkdir", "to_holding")]


def item_at(layout, current_folder: str, video_name: Optional[str] = None):
    """The layout item of the unit in current_folder (and with that first video name)."""
    found = [i for i in layout if i.current_folder == current_folder
             and (video_name is None or i.unit_id.endswith("/" + video_name) or i.unit_id == video_name)]
    assert len(found) == 1, (current_folder, video_name, [i.unit_id for i in layout])
    return found[0]


def steps(ops, kinds=("move", "mkdir", "to_holding")):
    return [o for o in ops if o.op in kinds]


# ---------------------------------------------------------------------------
# H1: Plex match ids already in the names
# ---------------------------------------------------------------------------

class PlexIdTagTest(unittest.TestCase):
    def test_plex_examples_with_ids_are_left_alone(self):
        for lib in ("rt_imdb", "rt_tmdb"):
            for settings in ID_CHOICES:
                layout, ops, _c = plan_files(self, LIBS[lib], settings)
                self.assertEqual(steps(ops), [], (lib, settings.id_tag))
                item = layout[0]
                self.assertEqual(item.target_folder, item.current_folder, (lib, settings.id_tag))
                self.assertEqual(item.target_video_names, [item.current_folder + ".mp4"])
                self.assertFalse(item.changed)

    def test_tagged_folders_among_other_movies(self):
        for settings in ID_CHOICES:
            layout, ops, _c = plan_files(self, LIBS["t_titles_ids"], settings)
            for folder in ("Heat (1995) {imdb-tt0113277}", "Up (2009) {tmdb-14160}"):
                item = item_at(layout, folder)
                self.assertEqual(item.target_folder, folder, settings.id_tag)
                self.assertEqual(item.target_video_names, [folder + ".mkv"])
                self.assertFalse([o for o in ops if o.unit_id == item.unit_id], settings.id_tag)

    def test_default_never_adds_an_id_from_the_movie_info(self):
        files = [("Batman Begins (2005)/Batman Begins (2005).mp4", V),
                 ("Batman Begins (2005)/Batman Begins (2005).nfo",
                  nfo("Batman Begins", 2005, imdb="tt0372784", tmdb="272"))]
        layout, ops, _c = plan_files(self, files)
        self.assertEqual(layout[0].target_folder, "Batman Begins (2005)")
        self.assertEqual(steps(ops), [])
        layout, _o, _c = plan_files(self, files, Settings(id_tag="imdb"))
        self.assertEqual(layout[0].target_folder, "Batman Begins (2005) {imdb-tt0372784}")
        self.assertEqual(layout[0].target_video_names, ["Batman Begins (2005).mp4"])

    def test_loose_file_with_an_id_gets_a_folder_with_the_id(self):
        name = "Batman Begins (2005) {imdb-tt0372784}"
        for settings in ID_CHOICES:
            layout, ops, _c = plan_files(self, [(name + ".mp4", V)], settings)
            self.assertEqual(layout[0].target_folder, name, settings.id_tag)
            self.assertEqual(to.move_map(ops), {name + ".mp4": name + "/" + name + ".mp4"})

    def test_untidy_folder_keeps_its_id(self):
        folder = "Batman.Begins.2005.1080p.BluRay.x264 {imdb-tt0372784}"
        files = [(folder + "/Batman.Begins.2005.1080p.BluRay.x264.mkv", V),
                 (folder + "/Batman.Begins.2005.1080p.BluRay.x264.en.srt", SRT)]
        for settings in ID_CHOICES:
            layout, ops, _c = plan_files(self, files, settings)
            item = layout[0]
            self.assertEqual(item.target_folder, "Batman Begins (2005) {imdb-tt0372784} [1080p]")
            # the file had no id, so it gets the plain name (as with id_tag="imdb" before)
            self.assertEqual(item.target_video_names, ["Batman Begins (2005) [1080p].mkv"])
            self.assertEqual(to.move_map(ops)[files[1][0]],
                             "Batman Begins (2005) {imdb-tt0372784} [1080p]/Batman Begins (2005) [1080p].en.srt")

    def test_id_in_the_file_name_only_stays_there(self):
        files = [("Heat (1995)/Heat (1995) {imdb-tt0113277}.mkv", V),
                 ("Heat (1995)/Heat (1995) {imdb-tt0113277}.en.srt", SRT)]
        layout, ops, _c = plan_files(self, files)
        self.assertEqual(steps(ops), [])
        self.assertEqual(layout[0].target_folder, "Heat (1995)")
        # An id choice puts an id on the folder; it takes the file's own tag (any kind), so
        # the file keeps its name and the folder and the file never name different ids.
        for settings in ID_CHOICES[1:]:
            layout, ops, _c = plan_files(self, files, settings)
            new = "Heat (1995) {imdb-tt0113277}"
            self.assertEqual(layout[0].target_folder, new, settings.id_tag)
            self.assertEqual(to.move_map(ops), {f: new + "/" + f.split("/", 1)[1] for f, _s in files})

    def test_an_id_tag_is_never_swapped_for_another_kind(self):
        folder = "Batman Begins (2005) {tmdb-272}"
        files = [(folder + "/" + folder + ".mp4", V),
                 (folder + "/" + folder + ".nfo", nfo("Batman Begins", 2005, imdb="tt0372784", tmdb="272"))]
        for settings in ID_CHOICES:
            layout, ops, _c = plan_files(self, files, settings)
            self.assertEqual(layout[0].target_folder, folder, settings.id_tag)
            self.assertEqual(steps(ops), [], settings.id_tag)
            self.assertFalse(any("Plex match id" in n for n in layout[0].notes))

    def test_an_id_that_disagrees_with_the_movie_info_stays_with_a_note(self):
        folder = "Batman Begins (2005) {imdb-tt0000001}"
        files = [(folder + "/" + folder + ".mp4", V),
                 (folder + "/" + folder + ".nfo", nfo("Batman Begins", 2005, imdb="tt0372784"))]
        for settings in ID_CHOICES:
            layout, ops, _c = plan_files(self, files, settings)
            item = layout[0]
            self.assertEqual(item.target_folder, folder, settings.id_tag)
            self.assertEqual(steps(ops), [], settings.id_tag)
            notes = [n for n in item.notes if "Plex match id" in n]
            self.assertEqual(len(notes), 1, item.notes)
            self.assertIn("{imdb-tt0000001}", notes[0])
            self.assertIn("tt0372784", notes[0])

    def test_a_disputed_id_carried_to_a_new_name_needs_review(self):
        # A confident nfo with another imdb id: the tag in the name is kept (Plex uses it
        # today), but the moves that carry it to the tidy name need the user's OK.
        folder = "Batman.Begins.2005.1080p {imdb-tt0000001}"
        files = [(folder + "/Batman.Begins.2005.1080p.mkv", V),
                 (folder + "/Batman.Begins.2005.1080p.nfo", nfo("Batman Begins", 2005, imdb="tt0372784"))]
        for settings in ID_CHOICES:
            layout, ops, _c = plan_files(self, files, settings)
            self.assertEqual(layout[0].target_folder, "Batman Begins (2005) {imdb-tt0000001} [1080p]")
            moves = [o for o in ops if o.op == "move"]
            self.assertEqual(len(moves), 2, settings.id_tag)
            self.assertEqual({o.status for o in moves}, {"review"}, settings.id_tag)
        # the same movie without a disputed id still moves automatically
        clean = [(f.replace(" {imdb-tt0000001}", ""), s) for f, s in files]
        _layout, ops, _c = plan_files(self, clean)
        self.assertEqual({o.status for o in ops if o.op == "move"}, {"auto"})

    def test_multi_part_movie_keeps_the_id_on_its_folder(self):
        folder = "Batman Begins (2005) {imdb-tt0372784}"
        files = [(folder + "/" + folder + " - pt1.mp4", V), (folder + "/" + folder + " - pt2.mp4", V)]
        layout, _ops, _c = plan_files(self, files)
        self.assertEqual(layout[0].target_folder, folder)
        self.assertEqual(len(layout[0].target_video_names), 2)

    def test_hand_built_copy_with_an_id_tag_in_a_shared_folder(self):
        # Two movies loose in one folder: each new folder takes the id from its own video.
        a = to.make_unit("Misc", ["Heat (1995) {imdb-tt0113277}.mkv"], shared=True)
        b = to.make_unit("Misc", ["Ronin (1998).mkv"], shared=True)
        ids = {a.id: to.ident(a, "Heat", 1995, key="name:heat|1995"),
               b.id: to.ident(b, "Ronin", 1998, key="name:ronin|1998")}
        layout, ops, _c = to.run_plan(self, to.make_scan([a, b]), ids)
        self.assertEqual(to.item_for(layout, a.id).target_folder, "Heat (1995) {imdb-tt0113277}")
        self.assertEqual(to.item_for(layout, a.id).target_video_names,
                         ["Heat (1995) {imdb-tt0113277}.mkv"])
        self.assertEqual(to.item_for(layout, b.id).target_folder, "Ronin (1998)")

    def test_round_trip_with_ids(self):
        for lib in ("rt_imdb", "rt_tmdb", "t_titles_ids"):
            for settings in ID_CHOICES:
                self.assertEqual(second_plan_steps(self, LIBS[lib], settings), [],
                                 (lib, settings.id_tag))


# ---------------------------------------------------------------------------
# H3a: units inside (or sharing) a tidy movie folder do not push it to " (2)"
# ---------------------------------------------------------------------------

class TidyFolderKeepsItsNameTest(unittest.TestCase):
    def test_bonus_folder_does_not_push_memento_to_2(self):
        layout, ops, _c = plan_files(self, LIBS["t_more"])
        memento = item_at(layout, "Memento (2000)")
        self.assertEqual(memento.target_folder, "Memento (2000)")
        self.assertEqual(memento.target_video_names, ["Memento (2000).mkv"])
        self.assertFalse(memento.changed)
        self.assertFalse(any('was added' in n for n in memento.notes))
        self.assertFalse([o for o in ops if o.unit_id == memento.unit_id and o.op == "move"])
        self.assertFalse(any("(2)" in (o.dst or "") for o in ops))
        # Today the scan still plans the video in Bonus/ as a movie of its own (audit H3(b),
        # a scan.py question); while it does, its moves need a look. When the scan treats it
        # as an extra of Memento, there is no such unit any more and this check is moot.
        for item in layout:
            if item.current_folder == "Memento (2000)/Bonus":
                self.assertTrue(all(o.status == "review" for o in ops
                                    if o.unit_id == item.unit_id and o.op == "move"))

    def test_badly_named_trailers_do_not_push_inception_to_2(self):
        layout, ops, _c = plan_files(self, LIBS["t_extras"])
        movie = item_at(layout, "Inception (2010)", "Inception (2010).mkv")
        self.assertEqual(movie.target_folder, "Inception (2010)")
        self.assertEqual(movie.target_video_names, ["Inception (2010).mkv"])
        self.assertFalse(movie.changed)
        self.assertFalse(any("(2)" in (o.dst or "") for o in ops))
        self.assertFalse([o for o in ops if o.unit_id == movie.unit_id and o.op == "move"])
        # the real movie's folder is never emptied or removed
        self.assertNotIn("Inception (2010)", [o.src for o in ops if o.op == "rmdir_if_empty"])

    def test_no_copy_numbers_in_any_audit_library(self):
        for lib, files in sorted(LIBS.items()):
            for settings in ID_CHOICES + (Settings(keep_1080p_with_4k=True),):
                layout, _ops, _c = plan_files(self, files, settings)
                numbered = [i.target_folder for i in layout if any("was added" in n for n in i.notes)]
                self.assertEqual(numbered, [], (lib, settings))

    def test_round_trip_is_stable(self):
        # Before the fix the movie went to " (2)" and came back on the next scan.
        for lib in ("t_more", "t_extras"):
            self.assertEqual(second_plan_steps(self, LIBS[lib]), [], lib)

    def test_disc_rip_left_alone_inside_a_tidy_folder(self):
        movie = to.make_unit("Memento (2000)", ["Memento (2000).mkv"])
        disc = to.make_unit("Memento (2000)/DVD", ["VIDEO_TS/VTS_01_1.VOB", "VIDEO_TS/VIDEO_TS.IFO"],
                            container="Memento (2000)", disc=True)
        ids = {movie.id: to.ident(movie, "Memento", 2000),
               disc.id: to.ident(disc, "Memento DVD", None, key="unit:" + disc.id, confidence="low")}
        layout, ops, _c = to.run_plan(self, to.make_scan([movie, disc]), ids)
        self.assertEqual(to.item_for(layout, movie.id).target_folder, "Memento (2000)")
        self.assertEqual(to.item_for(layout, disc.id).target_folder, "Memento (2000)/DVD")
        self.assertEqual(steps(ops), [])

    def test_moving_into_a_folder_that_holds_another_movie_is_still_avoided(self):
        # Only a movie already in the folder keeps it; one that would move INTO a folder
        # holding another movie still gets a new name, as before.
        nested = to.make_unit("Pixels (2015)/Bonus Movie (2010)", ["Bonus Movie (2010).mkv"],
                              container="Pixels (2015)")
        mover = to.make_unit("Pixels.2015.WEB", ["Pixels.2015.WEB.mkv"])
        ids = {nested.id: to.ident(nested, "Bonus Movie", 2010),
               mover.id: to.ident(mover, "Pixels", 2015)}
        layout, _ops, _c = to.run_plan(self, to.make_scan([nested, mover]), ids)
        self.assertEqual(to.item_for(layout, mover.id).target_folder, "Pixels (2015) (2)")


# ---------------------------------------------------------------------------
# M1 and M2: the text inside {edition-...}
# ---------------------------------------------------------------------------

class EditionTextTest(unittest.TestCase):
    def test_edition_text_is_capped_at_plex_limit_on_a_word_boundary(self):
        self.assertEqual(EDITION_MAX_CHARS, 32)
        self.assertEqual(movie_folder_name("Star Wars", 1977, "Despecialized Fan Restoration v2.7"),
                         "Star Wars (1977) {edition-Despecialized Fan Restoration}")
        self.assertEqual(movie_folder_name("Movie", 2001, "Extended 20th Anniversary Collectors Cut"),
                         "Movie (2001) {edition-Extended 20th Anniversary}")
        # a separator left at the end of the cut goes too
        self.assertEqual(movie_folder_name("Movie", 2001, "Alpha Beta Gamma Delta Epsilon - Zeta"),
                         "Movie (2001) {edition-Alpha Beta Gamma Delta Epsilon}")
        # exactly 32 characters stays; one word that is too long is cut inside the word
        self.assertEqual(movie_folder_name("Movie", 2001, "B" * 32), "Movie (2001) {edition-" + "B" * 32 + "}")
        self.assertEqual(movie_folder_name("Movie", 2001, "B" * 40), "Movie (2001) {edition-" + "B" * 32 + "}")
        # short editions are unchanged
        self.assertEqual(movie_folder_name("Alien", 1979, "Extended Edition", quality="4K HDR"),
                         "Alien (1979) {edition-Extended} [4K HDR]")
        self.assertEqual(movie_folder_name("Alien", 1979, "Director's Cut"),
                         "Alien (1979) {edition-Director's Cut}")

    def test_edition_as_written(self):
        self.assertEqual(movie_folder_name("Aliens", 1986, "Special Edition"),
                         "Aliens (1986) {edition-Special}")
        self.assertEqual(movie_folder_name("Aliens", 1986, "Special Edition", edition_text="Special Edition"),
                         "Aliens (1986) {edition-Special Edition}")
        long_text = "Extended 20th Anniversary Collectors Cut"
        self.assertEqual(movie_folder_name("Movie", 2001, long_text, edition_text=long_text),
                         "Movie (2001) {edition-Extended 20th Anniversary}")
        # the written spelling never adds a tag the tidy would not write
        self.assertEqual(movie_folder_name("Alien", 1979, "Remastered", edition_text="Remastered"),
                         "Alien (1979)")
        self.assertEqual(movie_folder_name("South Park - Bigger, Longer & Uncut", 1999, "Uncut",
                                           edition_text="Uncut"),
                         "South Park - Bigger, Longer & Uncut (1999)")

    def test_audit_editions(self):
        layout, ops, _c = plan_files(self, LIBS["t_editions"])
        expect = {
            "Kingdom of Heaven (2005) {edition-Director's Cut Roadshow Version}":
                "Kingdom of Heaven (2005) {edition-Director's Cut Roadshow Version}",
            "Star Wars (1977) {edition-Despecialized Fan Restoration v2.7}":
                "Star Wars (1977) {edition-Despecialized Fan Restoration}",
            "The Lord of the Rings - The Fellowship of the Ring (2001) {edition-Extended 20th Anniversary "
            "Collectors Cut}":
                "The Lord of the Rings - The Fellowship of the Ring (2001) {edition-Extended 20th Anniversary}",
            "Apocalypse Now (1979) {edition-The Final Cut 40th Anniversary Edition}":
                "Apocalypse Now (1979) {edition-The Final Cut 40th Anniversary}",
            "Brazil (1985) {edition-Love Conquers All}": "Brazil (1985) {edition-Love Conquers All}",
            "Avatar (2009) {edition-3D}": "Avatar (2009) {edition-3D}",
            # editions guessed from scene words still get the short word
            "Aliens.1986.Special.Edition.2160p.UHD.BluRay.x265": "Aliens (1986) {edition-Special} [4K]",
            "Blade.Runner.1982.Directors.Cut.1080p.BluRay.x264-GRP":
                "Blade Runner (1982) {edition-Director's Cut} [1080p]",
        }
        for current, target in expect.items():
            item = item_at(layout, current)
            self.assertEqual(item.target_folder, target)
            self.assertEqual(item.target_video_names, [target + ".mkv"])
        for op in ops:
            if op.op in ("move", "mkdir"):
                for text in re.findall(r"\{edition-([^{}]*)\}", op.dst):
                    self.assertLessEqual(len(text), EDITION_MAX_CHARS, op.dst)

    def test_special_edition_keeps_its_spelling(self):
        layout, ops, _c = plan_files(self, LIBS["t_more"])
        folder = "Aliens (1986) {edition-Special Edition}"
        item = item_at(layout, folder)
        self.assertEqual(item.target_folder, folder)
        self.assertEqual(item.target_video_names, [folder + ".mkv"])
        self.assertEqual(item.edition, "Special Edition")
        self.assertFalse([o for o in ops if o.unit_id == item.unit_id])
        # an edition named in the file only still goes on the folder too, in the short word
        gladiator = item_at(layout, "Gladiator (2000)")
        self.assertEqual(gladiator.target_folder, "Gladiator (2000) {edition-Extended}")

    def test_theatrical_and_remastered_still_get_no_tag(self):
        layout, _ops, _c = plan_files(self, LIBS["t_more"])
        self.assertEqual(item_at(layout, "Blade Runner (1982) {edition-Theatrical}").target_folder,
                         "Blade Runner (1982)")
        self.assertEqual(item_at(layout, "Jaws (1975) {edition-Remastered}").target_folder, "Jaws (1975)")

    def test_long_form_tag_stays_and_scene_word_gets_the_short_word(self):
        # The engine cannot tell a user's "{edition-Extended Edition}" from one it wrote before
        # 9 Nov 2026, so both keep the spelling; a scene word ("EXTENDED") still becomes "Extended".
        folder = "Gladiator (2000) {edition-Extended Edition}"
        layout, ops, _c = plan_files(self, [(folder + "/" + folder + ".mkv", V)])
        self.assertEqual(layout[0].target_folder, folder)
        self.assertEqual(steps(ops), [])
        layout, _o, _c = plan_files(self, [("Gladiator.2000.EXTENDED.1080p.BluRay.x264/"
                                             "Gladiator.2000.EXTENDED.1080p.BluRay.x264.mkv", V)])
        self.assertEqual(layout[0].target_folder, "Gladiator (2000) {edition-Extended} [1080p]")

    def test_movie_info_with_another_edition_wins_over_the_tag(self):
        folder = "Blade Runner (1982) {edition-Extended}"
        files = [(folder + "/" + folder + ".mkv", V),
                 (folder + "/" + folder + ".nfo", nfo("Blade Runner", 1982, imdb="tt0083658",
                                                      edition="Director's Cut"))]
        layout, _ops, _c = plan_files(self, files)
        self.assertEqual(layout[0].target_folder, "Blade Runner (1982) {edition-Director's Cut}")

    def test_versions_share_the_written_edition(self):
        k4 = to.make_unit("Aliens (1986) {edition-Special Edition}",
                          ["Aliens (1986) {edition-Special Edition}.mkv"], tier=2160)
        hd = to.make_unit("Aliens.1986.Special.Edition.1080p", ["Aliens.1986.Special.Edition.1080p.mkv"],
                          tier=1080)
        key = "imdb:tt0090605"
        ids = {k4.id: to.ident(k4, "Aliens", 1986, key=key, edition="Special Edition"),
               hd.id: to.ident(hd, "Aliens", 1986, key=key, edition="Special Edition")}
        group = DuplicateGroup(key + "|Special Edition", "Aliens", 1986, "Special Edition", key,
                               [Member(k4.id, "keep", "best"), Member(hd.id, "keep", "1080p too")],
                               k4.id, "auto", flags=["4k_and_1080p"])
        layout, _ops, _c = to.run_plan(self, to.make_scan([k4, hd]), ids, [group],
                                       settings=Settings(keep_1080p_with_4k=True))
        self.assertEqual({i.target_folder for i in layout}, {"Aliens (1986) {edition-Special Edition} [4K]"})
        self.assertEqual(to.item_for(layout, k4.id).target_video_names,
                         ["Aliens (1986) {edition-Special Edition} - 4K.mkv"])
        self.assertEqual(to.item_for(layout, hd.id).target_video_names,
                         ["Aliens (1986) {edition-Special Edition} - 1080p.mkv"])

    def test_round_trip_with_editions(self):
        for lib in ("t_editions", "t_more", "rt_editions_folders"):
            self.assertEqual(second_plan_steps(self, LIBS[lib]), [], lib)


# ---------------------------------------------------------------------------
# M6: artwork Plex can show
# ---------------------------------------------------------------------------

class PlexReadableArtworkTest(unittest.TestCase):
    def test_audit_heat_keeps_the_pictures_plex_can_show(self):
        layout, ops, _c = plan_files(self, LIBS["t_more"])
        heat = item_at(layout, "Heat (1995)")
        held = {o.src: o for o in ops if o.op == "to_holding" and o.unit_id == heat.unit_id}
        self.assertEqual(sorted(held), ["Heat (1995)/fanart.gif", "Heat (1995)/poster.webp"])
        self.assertEqual(held["Heat (1995)/poster.webp"].reason,
                         "Second poster picture for this movie; Plex cannot show .webp pictures, "
                         "so poster.jpg is kept.")
        self.assertEqual(held["Heat (1995)/poster.webp"].category, "cleanup")
        self.assertFalse([o for o in ops if o.op == "move" and o.unit_id == heat.unit_id])
        self.assertNotIn("poster", heat.missing_art)
        self.assertNotIn("fanart", heat.missing_art)

    def test_same_format_pictures_keep_the_old_rule(self):
        u = to.make_unit("Ronin (1998)", ["Ronin (1998).mkv", ("poster.jpg", 300_000),
                                          ("folder.jpg", 500_000)])
        layout, ops, _c = to.run_plan(self, to.make_scan([u]), {u.id: to.ident(u, "Ronin", 1998)})
        held = [o for o in ops if o.op == "to_holding"]
        self.assertEqual([o.src for o in held], ["Ronin (1998)/poster.jpg"])
        self.assertEqual(held[0].reason,
                         "Second poster picture for this movie; the bigger one is kept as poster.jpg.")
        self.assertEqual(to.move_map(ops), {"Ronin (1998)/folder.jpg": "Ronin (1998)/poster.jpg"})

    def test_a_picture_plex_cannot_show_is_still_used_when_it_is_the_only_one(self):
        u = to.make_unit("Ronin (1998)", ["Ronin (1998).mkv", ("cover.webp", 300_000)])
        layout, ops, _c = to.run_plan(self, to.make_scan([u]), {u.id: to.ident(u, "Ronin", 1998)})
        self.assertEqual(to.move_map(ops), {"Ronin (1998)/cover.webp": "Ronin (1998)/poster.webp"})
        self.assertEqual([o for o in ops if o.op == "to_holding"], [])

    def test_smaller_unreadable_picture_keeps_the_old_reason(self):
        u = to.make_unit("Ronin (1998)", ["Ronin (1998).mkv", ("poster.jpg", 500_000),
                                          ("poster.gif", 100_000)])
        _layout, ops, _c = to.run_plan(self, to.make_scan([u]), {u.id: to.ident(u, "Ronin", 1998)})
        held = [o for o in ops if o.op == "to_holding"]
        self.assertEqual([o.src for o in held], ["Ronin (1998)/poster.gif"])
        self.assertIn("the bigger one is kept as poster.jpg", held[0].reason)


# ---------------------------------------------------------------------------
# Plex's own examples stay as they are
# ---------------------------------------------------------------------------

class AlreadyTidyTest(unittest.TestCase):
    def test_plex_examples_plan_no_step(self):
        for lib in ALREADY_TIDY:
            for settings in ID_CHOICES + (Settings(quality_tags=False),):
                layout, ops, _c = plan_files(self, LIBS[lib], settings)
                self.assertEqual(steps(ops), [], (lib, settings))
                self.assertFalse(any(i.changed for i in layout), lib)


if __name__ == "__main__":
    unittest.main()
