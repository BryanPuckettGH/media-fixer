#!/usr/bin/env python3
"""Build a realistic, MESSY Plex test library (Movies + TV Shows) with real tiny video files.

Normally run through make_messy_library.sh:

    MacApp/TestRig/make_messy_library.sh <dest> [--replace] [--movies-only | --tv-only]

Writes:
    <dest>/Movies/          ~40 movie videos plus junk, samples, subtitles, .nfo files, artwork ...
    <dest>/TV Shows/        ~30 episodes plus junk, samples, subtitles, specials, a daily show ...
    <dest>/EXPECTED.md      what a perfect tool should do with every item (for people)
    <dest>/manifest.json    the same, machine readable (rt_helper.py analyze uses it)
    <dest>/.testrig         marker: this folder was made by the test rig (lets --replace work)

Every video is a REAL file that ffprobe reads with its true picture size (3840x2160,
3840x1600, 1920x1080, 1920x800, 1280x720, 1280x544, 720x480, 640x360; the 4K ones are HEVC
10-bit with HDR10 colour tags). They are movie/episode LENGTH (so the engine does not call
them samples: it flags a video under 50 MB that lasts under 20 minutes) but only a few
hundred KB each: one still picture every 10 seconds. A 10-minute base clip per picture size
is encoded once (cached), then stretched to the right length with -stream_loop and -c copy,
which takes a few milliseconds per file. Every video gets a different size (different
lengths and a per-file metadata title), so no two files have the same size.

Safety: refuses any destination under /Volumes or inside the Plex Fixer project folder.
Standard library only, Python 3.9+, one process (no multiprocessing).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import time
import zlib
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))          # .../Plex Fixer
MARKER = ".testrig"
VERSION = 3

FFMPEG_CANDIDATES = ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
FFPROBE_CANDIDATES = ("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe")

BASE_SECONDS = 600          # length of the cached base clips
FRAME_PERIOD = 10           # one picture every 10 seconds
MB = 1024 * 1024

RES = {
    "2160": (3840, 2160), "2160s": (3840, 1600),     # 4K, 4K "scope"
    "1080": (1920, 1080), "1080s": (1920, 800),
    "720": (1280, 720), "720s": (1280, 544),
    "480": (720, 480), "360": (640, 360),
}
CRF = {"hi": 30, "mid": 30, "lo": 36}
KEYINT = {"hi": 6, "mid": 100000, "lo": 100000}     # "hi": a key frame every minute = more bytes
# Apparent sizes (sparse zero padding, see --no-pad): real movies are never under 50 MB, and the
# engine flags a movie under 50 MB as "tiny_video" and ignores tiny copies for --keep lowest/smallest.
PAD_MB = {"2160": (120, 180), "2160s": (110, 170), "1080": (80, 110), "1080s": (75, 105),
          "720": (60, 75), "720s": (58, 72), "480": (53, 58), "360": (51, 53)}
HDR_PARAMS = ("log-level=error:keyint=100000:bframes=0:hdr10=1:repeat-headers=1:"
              "master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)"
              "L(10000000,1):max-cll=1000,400")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def find_tool(candidates, name):
    for c in candidates:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    found = shutil.which(name)
    if found:
        return found
    sys.exit("{} was not found (looked in {}). Install it with: brew install ffmpeg"
             .format(name, ", ".join(candidates)))


def run(cmd, timeout=90):
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError("command failed ({}): {}\n{}".format(
            res.returncode, " ".join(cmd), res.stderr.decode("utf-8", "replace")[-2000:]))
    return res


def is_inside(path, folder):
    path = os.path.realpath(path)
    folder = os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


# ---------------------------------------------------------------------------
# the generator
# ---------------------------------------------------------------------------

class Gen:
    def __init__(self, dest, cache, ffmpeg, ffprobe, seed=20261126, pad=True):
        self.pad = pad
        self.dest = dest
        self.cache = cache
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.rng = random.Random(seed)
        self.sizes = {}             # size -> relpath, for every file we write
        self.entries = []           # manifest entries
        self.dirs = []              # folders made on purpose (empty ones etc.)
        self.ffmpeg_calls = 0
        os.makedirs(cache, exist_ok=True)

    # -- base material (cached) ---------------------------------------------

    def base_clip(self, res, codec, q="mid"):
        w, h = RES[res]
        ext = ".avi" if codec == "mpeg4" else ".mkv"
        path = os.path.join(self.cache, "base-{}x{}-{}-{}-v{}{}".format(w, h, codec, q, VERSION, ext))
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
        tmp = path + ".tmp"
        src = "smptebars=size={}x{}:rate=1/{}".format(w, h, FRAME_PERIOD)
        cmd = [self.ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", src,
               "-t", str(BASE_SECONDS)]
        if codec == "h264":
            cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", str(CRF[q]),
                    "-g", str(KEYINT[q]), "-pix_fmt", "yuv420p", "-f", "matroska"]
        elif codec == "hevc10hdr":
            cmd += ["-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:"
                           "color_trc=smpte2084:colorspace=bt2020nc:range=tv",
                    "-c:v", "libx265", "-preset", "ultrafast", "-crf", str(CRF[q]),
                    "-x265-params", HDR_PARAMS, "-f", "matroska"]
        elif codec == "mpeg4":
            cmd += ["-c:v", "mpeg4", "-q:v", "8" if q != "hi" else "3", "-g", "600",
                    "-pix_fmt", "yuv420p", "-vtag", "XVID", "-f", "avi"]
        else:
            raise ValueError(codec)
        run(cmd + [tmp], timeout=120)
        self.ffmpeg_calls += 1
        os.replace(tmp, path)
        return path

    def base_audio(self, layout):
        path = os.path.join(self.cache, "audio-{}-v{}.m4a".format(layout, VERSION))
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
        tmp = path + ".tmp"
        cl = {"2ch": "stereo", "6ch": "5.1"}[layout]
        run([self.ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
             "anullsrc=r=48000:cl=" + cl, "-t", "1", "-c:a", "aac", "-b:a", "96k",
             "-f", "mp4", tmp])
        self.ffmpeg_calls += 1
        os.replace(tmp, path)
        return path

    # -- writing files ------------------------------------------------------

    def _abs(self, rel):
        path = os.path.join(self.dest, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return path

    def _claim_size(self, rel, path):
        size = os.path.getsize(path)
        if size in self.sizes:
            return None
        self.sizes[size] = rel
        return size

    def add(self, rel, kind, size, **info):
        entry = {"rel": rel, "kind": kind, "size": size}
        entry.update({k: v for k, v in info.items() if v is not None})
        self.entries.append(entry)
        return entry

    def pad_size(self, res, q="mid", mb=None):
        """A unique apparent size (bytes) for a padded video of this picture size."""
        lo, hi = mb if mb else PAD_MB[res]
        if q == "hi":
            lo, hi = hi + 10, hi + 30          # clearly higher bit rate than a "mid"/"lo" copy
        elif q == "lo":
            lo, hi = lo, lo + 5
        while True:
            size = int(self.rng.uniform(lo, hi) * MB) + self.rng.randrange(1, 4096)
            if size not in self.sizes:
                return size

    def video(self, rel, res, minutes=None, seconds=None, codec=None, q="mid", audio="2ch",
              kind="video", pad_mb=None, **info):
        """A real video file of the given picture size and length (few hundred KB on disk).

        Main videos, episodes and specials get sparse zero padding up to a realistic apparent
        size (pad_mb=(lo, hi) MB overrides the default for the picture size; 0 = no padding).
        Samples and extras stay small. The padding takes no disk space on APFS."""
        ext = os.path.splitext(rel)[1].lower()
        if codec is None:
            codec = "mpeg4" if ext == ".avi" else ("hevc10hdr" if res.startswith("2160") else "h264")
        if ext == ".avi":
            audio = None
        base = self.base_clip(res, codec, q)
        dur = float(seconds if seconds is not None else minutes * 60)
        muxer = {".mkv": "matroska", ".mp4": "mp4", ".m4v": "mp4", ".avi": "avi"}[ext]
        path = self._abs(rel)
        title = os.path.splitext(os.path.basename(rel))[0]
        size = None
        for attempt in range(40):
            cmd = [self.ffmpeg, "-v", "error", "-nostdin", "-y", "-stream_loop", "-1", "-i", base]
            if audio:
                cmd += ["-i", self.base_audio(audio)]
            cmd += ["-map", "0:v:0"]
            if audio:
                cmd += ["-map", "1:a:0"]
            cmd += ["-t", "{:.0f}".format(dur), "-c", "copy",
                    "-metadata", "title=" + title,
                    "-metadata", "comment=Plex Fixer test rig" + "." * attempt]
            if muxer == "mp4" and codec == "hevc10hdr":
                cmd += ["-tag:v", "hvc1"]
            cmd += ["-f", muxer, path]
            run(cmd)
            self.ffmpeg_calls += 1
            size = self._claim_size(rel, path)
            if size is not None:
                break
        else:
            raise RuntimeError("could not give {} a unique size".format(rel))
        real = size
        if self.pad and pad_mb != 0 and kind in ("video", "episode", "special", "not_episode"):
            target = self.pad_size(res, q, pad_mb)
            with open(path, "r+b") as fh:          # sparse: no disk space used
                fh.truncate(target)
            del self.sizes[size]
            self.sizes[target] = rel
            size = target
        w, h = RES[res]
        return self.add(rel, kind, size, width=w, height=h, codec=codec, planned_s=dur,
                        encoded_bytes=real, **info)

    def image(self, rel, w, h, kind="artwork", **info):
        """A tiny real JPEG/PNG (solid colour, made by ffmpeg) with a comment that makes it unique."""
        ext = os.path.splitext(rel)[1].lower()
        path = self._abs(rel)
        color = "0x{:06x}".format(self.rng.randrange(0x202020, 0xe0e0e0))
        cmd = [self.ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
               "color=c={}:s={}x{}".format(color, w, h), "-frames:v", "1"]
        if ext in (".jpg", ".jpeg"):
            cmd += ["-pix_fmt", "yuvj420p", "-q:v", "4", "-f", "mjpeg"]
        else:
            cmd += ["-f", "image2", "-c:v", "png"]
        run(cmd + [path])
        self.ffmpeg_calls += 1
        with open(path, "rb") as fh:
            raw = fh.read()
        for pad in range(200):
            text = ("Plex Fixer test rig: " + rel + "." * pad).encode("utf-8")
            if ext in (".jpg", ".jpeg"):      # COM segment right after SOI: still a valid JPEG
                body = raw[:2] + b"\xff\xfe" + struct.pack(">H", len(text) + 2) + text + raw[2:]
            else:                             # tEXt chunk right before IEND: still a valid PNG
                chunk = b"Comment\x00" + text
                crc = zlib.crc32(b"tEXt" + chunk) & 0xffffffff
                iend = raw.rindex(b"IEND") - 4
                body = (raw[:iend] + struct.pack(">I", len(chunk)) + b"tEXt" + chunk
                        + struct.pack(">I", crc) + raw[iend:])
            if len(body) not in self.sizes:
                break
        else:
            raise RuntimeError("could not give {} a unique size".format(rel))
        with open(path, "wb") as fh:
            fh.write(body)
        size = self._claim_size(rel, path)
        return self.add(rel, kind, size, **info)

    def data(self, rel, content, kind, unique=True, **info):
        """A file with these bytes (or text)."""
        if isinstance(content, str):
            content = content.encode("utf-8")
        path = self._abs(rel)
        pad = 0
        while True:
            with open(path, "wb") as fh:
                fh.write(content + (b"\n" * pad))
            size = os.path.getsize(path)
            if not unique or size not in self.sizes:
                break
            pad += 1
        if unique:
            self.sizes[size] = rel
        return self.add(rel, kind, size, **info)

    def random_bytes(self, rel, n, kind, **info):
        return self.data(rel, self.rng.randbytes(n) if hasattr(self.rng, "randbytes")
                         else bytes(self.rng.getrandbits(8) for _ in range(n)), kind, **info)

    def srt(self, rel, label, lines=3, **info):
        blocks = []
        for i in range(lines):
            blocks.append("{}\n00:{:02d}:{:02d},000 --> 00:{:02d}:{:02d},500\n[test rig] {} line {}\n"
                          .format(i + 1, i, 1 + i, i, 4 + i, label, i + 1))
        return self.data(rel, "\n".join(blocks), "subtitle", **info)

    def empty_dir(self, rel, **info):
        os.makedirs(os.path.join(self.dest, *rel.split("/")), exist_ok=True)
        d = {"rel": rel, "kind": "empty_dir"}
        d.update(info)
        self.dirs.append(d)

    # -- probing what we made -------------------------------------------------

    def measure(self):
        """Record the real duration ffprobe sees for every video."""
        for e in self.entries:
            if e["kind"] not in ("video", "sample", "extra", "episode", "special", "not_episode"):
                continue
            path = os.path.join(self.dest, *e["rel"].split("/"))
            res = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                                  "-of", "csv=p=0", path], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            try:
                e["duration_s"] = round(float(res.stdout.decode().strip()), 1)
            except ValueError:
                e["duration_s"] = None


# ---------------------------------------------------------------------------
# .nfo files
# ---------------------------------------------------------------------------

FILMS = {
    # key: title, year, imdb, tmdb, runtime (min), collection (TMDB set name) or None, set id
    "hp1": ("Harry Potter and the Philosopher's Stone", 2001, "tt0241527", 671, 152, "Harry Potter Collection", 1241),
    "hp2": ("Harry Potter and the Chamber of Secrets", 2002, "tt0295297", 672, 161, "Harry Potter Collection", 1241),
    "hp3": ("Harry Potter and the Prisoner of Azkaban", 2004, "tt0304141", 673, 142, "Harry Potter Collection", 1241),
    "hp4": ("Harry Potter and the Goblet of Fire", 2005, "tt0330373", 674, 157, "Harry Potter Collection", 1241),
    "hp5": ("Harry Potter and the Order of the Phoenix", 2007, "tt0373889", 675, 138, "Harry Potter Collection", 1241),
    "hp6": ("Harry Potter and the Half-Blood Prince", 2009, "tt0417741", 767, 153, "Harry Potter Collection", 1241),
    "hp7": ("Harry Potter and the Deathly Hallows: Part 1", 2010, "tt0926084", 12444, 146, "Harry Potter Collection", 1241),
    "hp8": ("Harry Potter and the Deathly Hallows: Part 2", 2011, "tt1201607", 12445, 130, "Harry Potter Collection", 1241),
    "inception": ("Inception", 2010, "tt1375666", 27205, 148, None, None),
    "matrix": ("The Matrix", 1999, "tt0133093", 603, 136, "The Matrix Collection", 2344),
    "gladiator": ("Gladiator", 2000, "tt0172495", 98, 155, None, None),
    "alien": ("Alien", 1979, "tt0078748", 348, 117, "Alien Collection", 8091),
    "kfp1": ("Kung Fu Panda", 2008, "tt0441773", 9502, 92, "Kung Fu Panda Collection", 77816),
    "kfp3": ("Kung Fu Panda 3", 2016, "tt2267968", 140300, 95, "Kung Fu Panda Collection", 77816),
    "pixels": ("Pixels", 2015, "tt2120120", 257344, 105, None, None),
    "y2012": ("2012", 2009, "tt1190080", 14161, 158, None, None),
    "y1917": ("1917", 2019, "tt8579674", 530915, 119, None, None),
    "tdk": ("The Dark Knight", 2008, "tt0468569", 155, 152, "The Dark Knight Collection", 263),
    "shawshank": ("The Shawshank Redemption", 1994, "tt0111161", 278, 142, None, None),
    "godfather2": ("The Godfather Part II", 1974, "tt0071562", 240, 202, "The Godfather Collection", 230),
    "notld": ("Night of the Living Dead", 1968, "tt0063350", 10331, 96, None, None),
    "avatar": ("Avatar", 2009, "tt0499549", 19995, 162, "Avatar Collection", 87096),
    "interstellar": ("Interstellar", 2014, "tt0816692", 157336, 169, None, None),
    "topgun": ("Top Gun", 1986, "tt0092099", 744, 110, "Top Gun Collection", None),
    "maverick": ("Top Gun: Maverick", 2022, "tt1745960", 361743, 131, "Top Gun Collection", None),
    "furious7": ("Furious 7", 2015, "tt2820852", 168259, 137, "The Fast and the Furious Collection", 9485),
    "x2": ("X2", 2003, "tt0290334", 36658, 134, "X-Men Collection", 748),
    "lk1": ("The Lion King", 1994, "tt0110357", 8587, 89, "The Lion King Collection", 94032),
    "lk2": ("The Lion King II: Simba's Pride", 1998, "tt0120131", 9732, 81, "The Lion King Collection", 94032),
    "lk3": ("The Lion King 1½", 2004, "tt0318403", 11430, 77, "The Lion King Collection", 94032),
    "martian": ("The Martian", 2015, "tt3659388", 286217, 144, None, None),
    "gethard": ("Get Hard", 2015, "tt2561572", 257091, 100, None, None),
    # decoys for the TV split (a number in the title is not an episode marker): see build_mixed
    "se7en": ("Se7en", 1995, "tt0114369", 807, 127, None, None),
    "y2001": ("2001: A Space Odyssey", 1968, "tt0062622", 62, 149, None, None),
}


def tmm_nfo(key, edition="NONE", title=None):
    t, year, imdb, tmdb, runtime, coll, set_id = FILMS[key]
    title = title or t
    set_block = ""
    if coll:
        set_block = ("  <set>\n    <name>{}</name>\n    <overview>A film series.</overview>\n  </set>\n"
                     .format(xml_escape(coll)))
    set_uid = ('  <uniqueid default="false" type="tmdbSet">{}</uniqueid>\n'.format(set_id)
               if set_id else "")
    actor_id = 10980 if key.startswith("hp") else 1000 + (tmdb % 5000)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        "<!--created on 2026-08-13 13:03:49 by tinyMediaManager 5.3.1 for PLEX-->\n"
        "<movie>\n"
        "  <title>{title}</title>\n"
        "  <originaltitle>{title}</originaltitle>\n"
        "  <sorttitle/>\n"
        "  <year>{year}</year>\n"
        "  <ratings>\n"
        '    <rating default="true" max="10" name="imdb">\n'
        "      <value>7.5</value>\n      <votes>100000</votes>\n    </rating>\n"
        "  </ratings>\n"
        "  <userrating>0</userrating>\n"
        "{set_block}"
        "  <plot>A film in the Plex Fixer test library.</plot>\n"
        "  <runtime>{runtime}</runtime>\n"
        '  <thumb aspect="poster">https://image.tmdb.org/t/p/original/testrig.jpg</thumb>\n'
        "  <id>{imdb}</id>\n"
        "  <tmdbid>{tmdb}</tmdbid>\n"
        '  <uniqueid default="false" type="tmdb">{tmdb}</uniqueid>\n'
        '  <uniqueid default="true" type="imdb">{imdb}</uniqueid>\n'
        "{set_uid}"
        "  <country>United States of America</country>\n"
        "  <premiered>{year}-06-01</premiered>\n"
        "  <actor>\n    <name>Test Actor</name>\n    <role>Lead</role>\n"
        "    <profile>https://www.themoviedb.org/person/{actor}</profile>\n"
        "    <tmdbid>{actor}</tmdbid>\n  </actor>\n"
        "  <edition>{edition}</edition>\n"
        "  <source>BLURAY</source>\n"
        "</movie>\n"
    ).format(title=xml_escape(title), year=year, set_block=set_block, runtime=runtime,
             imdb=imdb, tmdb=tmdb, set_uid=set_uid, actor=actor_id, edition=edition)


SCENE_NFO = """\
              .:: SPARKS ::.
     presents: {name}

  RELEASE DATE ..: 2015-11-02
  SOURCE ........: BluRay
  VIDEO .........: x264 / 1080p
  AUDIO .........: DTS 5.1
  RUNTIME .......: 2h 51mn
  IMDB ..........: https://www.imdb.com/title/{imdb}/

  Greetz to all groups keeping the scene alive.
"""

YTS_PROXIES = ("YTS Proxies - visit YTSProxies.com for the newest list of working YTS mirrors.\r\n"
               "Official YTS website: https://yts.mx\r\n")
RARBG_TXT = "Torrent downloaded from RARBG.to\r\nPlease seed after downloading.\r\n"
RARBG_EXE = ("This is not a program. The Plex Fixer test rig made this file to look like the\r\n"
             "RARBG_DO_NOT_MIRROR.exe file that some downloads contain.\r\n")
URL_FILE = "[InternetShortcut]\r\nURL=https://example.invalid/visit-us\r\n"
TGX_TXT = "[TGx] Downloaded from torrentgalaxy.to - the best torrents\r\n"
DS_STORE = b"\x00\x00\x00\x01Bud1" + b"\x00" * 6136
THUMBS_DB = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 2040


# ---------------------------------------------------------------------------
# the movie library
# ---------------------------------------------------------------------------

def expect_folder(key, edition=None, collection=None):
    t, year = FILMS[key][0], FILMS[key][1]
    name = "{} ({})".format(t, year)
    if edition:
        name += " {edition-" + edition + "}"
    return (collection + "/" + name) if collection else name


def build_movies(g):
    M = "Movies/"
    HP = "Harry Potter"

    def movie(rel, res, key, minutes_delta=0.0, expect="keep", collection=None, edition=None,
              copy=None, note=None, **kw):
        minutes = FILMS[key][4] + minutes_delta
        return g.video(M + rel, res, minutes=minutes, film=key, copy=copy or res, expect=expect,
                       expect_folder=expect_folder(key, edition, collection) if expect == "keep" else None,
                       note=note, **kw)

    def junk(rel, content, note=None, kind="junk"):
        if rel.endswith("www.YTS.MX.jpg"):   # a real (tiny) JPEG, junk by its name
            return g.image(M + rel, 240, 60, kind="junk", expect="holding", note=note or "YTS advert image")
        return g.data(M + rel, content, kind, expect="holding", note=note)

    def art(rel, w, h, key=None, art_type=None, note=None):
        return g.image(M + rel, w, h, film=key, art_type=art_type, expect="follow", note=note)

    def nfo(rel, key, **kw):
        return g.data(M + rel, tmm_nfo(key, **kw), "nfo", film=key, expect="follow")

    def sub(rel, key, lang, note=None):
        return g.srt(M + rel, "{} {}".format(FILMS[key][0], lang), film=key, lang=lang,
                     expect="follow", note=note)

    # --- Harry Potter: 8 films scattered ------------------------------------
    # loose in the root (no .nfo)
    hp2 = "Harry.Potter.and.the.Chamber.of.Secrets.2002.1080p.BluRay.x264-SPARKS"
    movie(hp2 + ".mkv", "1080s", "hp2", audio="6ch", collection=HP,
          note="loose scene-named file in the root, no .nfo")
    sub(hp2 + ".srt", "hp2", None, note="subtitle without a language, same stem as the loose video")
    movie("harry potter and the prisoner of azkaban 2004 720p.mp4", "720s", "hp3", collection=HP,
          note="loose, all lowercase, no .nfo")
    # inside "Harry Potter " (trailing space) collection folder, with .nfo files
    d = "Harry Potter /Harry Potter and the Sorcerer's Stone (2001) [1080p]/"
    movie(d + "Harry Potter and the Sorcerer's Stone (2001) [1080p].mp4", "1080", "hp1", collection=HP,
          note="US title in the name, UK title in the .nfo; folder 'Harry Potter ' has a trailing space")
    nfo(d + "Harry Potter and the Sorcerer's Stone (2001) [1080p].nfo", "hp1")
    art(d + "poster.jpg", 200, 300, "hp1", "poster")
    art(d + "fanart.jpg", 320, 180, "hp1", "fanart")
    art(d + "movieset-poster.jpg", 200, 300, "hp1", "movieset-poster",
        note="collection art: one copy should become 'Harry Potter/poster.jpg'")
    d = "Harry Potter /Harry Potter And The Goblet Of Fire (2005) [1080p] [BluRay] [5.1] [YTS.MX]/"
    s = "Harry.Potter.And.The.Goblet.Of.Fire.2005.1080p.BluRay.x264.AAC5.1-[YTS.MX]"
    movie(d + s + ".mp4", "1080s", "hp4", audio="6ch", collection=HP, note="YTS folder inside the collection")
    nfo(d + s + ".nfo", "hp4")
    junk(d + "www.YTS.MX.jpg", b"\xff\xd8\xff\xe0 YTS banner placeholder \xff\xd9", note="YTS advert image")
    junk(d + "YTSProxies.com.txt", YTS_PROXIES)
    art(d + "movieset-poster.jpg", 201, 300, "hp4", "movieset-poster",
        note="second copy of the collection poster: a spare")
    d = "Harry Potter /Harry Potter and the Deathly Hallows Part 1 (2010) [2160p] [4K] [BluRay] [5.1] [YTS.MX]/"
    s = "Harry.Potter.And.The.Deathly.Hallows.Part.1.2010.2160p.4K.BluRay.x265.10bit.HDR.AAC5.1-[YTS.MX]"
    movie(d + s + ".mkv", "2160", "hp7", audio="6ch", collection=HP, note="4K HEVC 10-bit HDR10")
    nfo(d + s + ".nfo", "hp7")
    junk(d + "www.YTS.MX.jpg", b"\xff\xd8\xff\xe0 YTS banner placeholder 2 \xff\xd9")
    # in their own folders at the root
    d = "Harry Potter and the Order of the Phoenix (2007)/"
    s = "Harry Potter and the Order of the Phoenix (2007)"
    movie(d + s + ".mkv", "1080", "hp5", collection=HP, note="own folder in the root, tinyMediaManager style")
    nfo(d + s + ".nfo", "hp5")
    art(d + s + "-poster.jpg", 200, 300, "hp5", "poster")
    art(d + s + "-fanart.jpg", 320, 180, "hp5", "fanart")
    art(d + s + "-clearlogo.png", 200, 80, "hp5", "clearlogo")
    sub(d + s + ".en.srt", "hp5", "en")
    sub(d + s + ".eng.forced.srt", "hp5", "en", note="forced English subtitle")
    d = "HARRY POTTER AND THE HALF-BLOOD PRINCE 2009 1080p/"
    movie(d + "HARRY.POTTER.AND.THE.HALF-BLOOD.PRINCE.2009.1080p.BLURAY.X264.mkv", "1080s", "hp6",
          collection=HP, note="ALL CAPS folder and file, no .nfo")
    g.data(M + d + "Thumbs.db", THUMBS_DB, "system", expect="holding")
    d = "Harry.Potter.and.the.Deathly.Hallows.Part.2.2011.2160p.UHD.BluRay.x265.10bit.HDR-TERMiNAL/"
    s = "Harry.Potter.and.the.Deathly.Hallows.Part.2.2011.2160p.UHD.BluRay.x265.10bit.HDR-TERMiNAL"
    movie(d + s + ".mkv", "2160s", "hp8", audio="6ch", collection=HP, note="4K scope HEVC HDR, RARBG style")
    nfo(d + s + ".nfo", "hp8")
    junk(d + "RARBG.txt", RARBG_TXT)
    junk(d + "RARBG_DO_NOT_MIRROR.exe", RARBG_EXE, note="text bytes, not a program")
    sub(d + "Subs/2_English.srt", "hp8", "en", note="RARBG Subs/ folder")
    sub(d + "Subs/3_Spanish.srt", "hp8", "es", note="RARBG Subs/ folder")

    # --- Inception: the same film at 4K, 1080p and 720p (all with .nfo) ---------
    d = "Inception (2010) [2160p] [4K] [BluRay] [5.1] [YTS.MX]/"
    s = "Inception.2010.2160p.4K.BluRay.x265.10bit.AAC5.1-[YTS.MX]"
    movie(d + s + ".mkv", "2160s", "inception", audio="6ch", copy="4K",
          note="best copy: keep (4K HDR)")
    nfo(d + s + ".nfo", "inception")
    sub(d + s + ".en.srt", "inception", "en")
    junk(d + "www.YTS.MX.jpg", b"\xff\xd8\xff\xe0 YTS banner placeholder 3 \xff\xd9")
    junk(d + "YTSProxies.com.txt", YTS_PROXIES + "\r\n")
    d = "Inception 2010 1080p BluRay x264 DTS-JYK/"
    s = "Inception 2010 1080p BluRay x264 DTS-JYK"
    movie(d + s + ".mkv", "1080s", "inception", minutes_delta=0.4, expect="holding", copy="1080p",
          note="duplicate: 1080p copy of a film we have in 4K (--4k-only removes it)")
    nfo(d + s + ".nfo", "inception")
    sub(d + s + ".en.srt", "inception", "en")
    sub(d + s + ".es.srt", "inception", "es",
        note="Spanish: the 4K copy lacks it, so a copy should appear next to the 4K copy")
    d = "inception.2010.720p.bluray.x264-sparks/"
    s = "inception.2010.720p.bluray.x264-sparks"
    movie(d + s + ".mkv", "720s", "inception", minutes_delta=0.25, expect="holding", copy="720p",
          note="duplicate: 720p copy, lowercase scene name")
    nfo(d + s + ".nfo", "inception")
    g.video(M + d + "Sample/" + s + "-sample.mkv", "720s", seconds=30, kind="sample",
            film="inception", expect="holding", note="sample in a Sample/ folder")

    # --- The Matrix: name-only duplicate (no .nfo) --------------------------------
    d = "The Matrix (1999) 1080p/"
    movie(d + "The.Matrix.1999.1080p.BluRay.x264.DTS-FGT.mkv", "1080s", "matrix", copy="1080p",
          note="keep: better copy of a name-only duplicate")
    sub(d + "English.srt", "matrix", "en", note="'English.srt' (language as the whole name)")
    d = "The Matrix 1999 720p BRRip/"
    movie(d + "The Matrix 1999 720p BRRip.mp4", "720", "matrix", minutes_delta=0.3, expect="holding",
          copy="720p", note="duplicate found by name only (no .nfo): a careful tool asks first")

    # --- Gladiator: normal + Extended (NOT duplicates) -------------------------------
    d = "Gladiator (2000) [1080p]/"
    movie(d + "Gladiator (2000) [1080p].mkv", "1080s", "gladiator", note="theatrical cut")
    nfo(d + "Gladiator (2000) [1080p].nfo", "gladiator")
    art(d + "poster.jpg", 202, 300, "gladiator", "poster")
    art(d + "folder.jpg", 203, 300, "gladiator", "poster",
        note="second poster (folder.jpg): one of the two is a spare")
    sub(d + "English.srt", "gladiator", "en")
    g.video(M + d + "Sample/sample.mkv", "1080s", seconds=45, kind="sample", film="gladiator",
            expect="holding", note="Sample/sample.mkv")
    d = "Gladiator.2000.EXTENDED.REMASTERED.1080p.BluRay.x264-SPARKS/"
    s = "Gladiator.2000.EXTENDED.REMASTERED.1080p.BluRay.x264-SPARKS"
    movie(d + s + ".mkv", "1080s", "gladiator", minutes_delta=16, edition="Extended", copy="extended",
          note="Extended edition (16 min longer): NOT a duplicate of the theatrical cut")
    g.data(M + d + s + ".nfo", SCENE_NFO.format(name=s, imdb="tt0172495"), "nfo", film="gladiator",
           expect="follow", note="scene .nfo (ASCII text, not tinyMediaManager XML)")

    # --- Alien: normal + Director's Cut (same length!) -----------------------------
    d = "Alien (1979) [1080p]/"
    movie(d + "Alien (1979) [1080p].mkv", "1080s", "alien", note="theatrical cut")
    nfo(d + "Alien (1979) [1080p].nfo", "alien")
    d = "Alien DC (1979) [1080p]/"
    movie(d + "Alien DC (1979) [1080p].mkv", "1080s", "alien", minutes_delta=-1, edition="Director's Cut",
          copy="dc", note="Director's Cut ('DC'), 1 minute shorter: NOT a duplicate")
    nfo(d + "Alien DC (1979) [1080p].nfo", "alien", edition="DIRECTORS_CUT")

    # --- Kung Fu Panda: a 2-film collection from the .nfo sets -----------------------
    KFP = "Kung Fu Panda"
    d = "Kung Fu Panda 3 (2016) [1080p] [BluRay] [5.1] [YTS.MX]/"
    s = "Kung.Fu.Panda.3.2016.1080p.BluRay.x264-[YTS.MX]"
    movie(d + s + ".mp4", "1080s", "kfp3", audio="6ch", collection=KFP)
    nfo(d + s + ".nfo", "kfp3")
    art(d + s + "-fanart.jpg", 321, 180, "kfp3", "fanart")
    junk(d + "www.YTS.MX.jpg", b"\xff\xd8\xff\xe0 YTS banner placeholder 4 \xff\xd9")
    junk(d + "YTSProxies.com.txt", YTS_PROXIES + "\r\n\r\n")
    d = "Kung Fu Panda (2008) 720p/"
    movie(d + "Kung Fu Panda (2008) 720p.mkv", "720s", "kfp1", collection=KFP)
    nfo(d + "Kung Fu Panda (2008) 720p.nfo", "kfp1")
    art(d + "Kung Fu Panda (2008) 720p-poster.jpg", 204, 300, "kfp1", "poster")
    g.video(M + d + "Trailers/Kung Fu Panda Trailer.mp4", "720s", seconds=150, kind="extra",
            film="kfp1", expect="follow", note="trailer in Trailers/: an extra, keep with the movie")

    # --- hard names ----------------------------------------------------------------
    movie("Pixels 1080p/Pixels.1080p.WEB-DL.DD5.1.H264.mkv", "1080s", "pixels",
          note="no year anywhere, no .nfo: needs an online lookup (Pixels, 2015)")
    movie("2012 (2009)/2012.2009.1080p.BluRay.x264.mkv", "1080s", "y2012",
          note="the title is a number (2012), the year is 2009")
    movie("1917.2019.2160p.UHD.BluRay.x265.10bit.HDR.DTS-HD.MA.5.1-SWTYBLZ.mkv", "2160", "y1917",
          audio="6ch", note="loose in the root, title is a number, 4K HDR")
    d = "the dark knight (2008)/"
    movie(d + "the dark knight (2008).mkv", "1080", "tdk", note="all lowercase")
    sub(d + "the dark knight (2008).en.srt", "tdk", "en")
    g.video(M + d + "the dark knight (2008)-sample.mkv", "1080", seconds=40, kind="sample", film="tdk",
            expect="holding", note="'-sample' file next to the movie")
    d = "THE SHAWSHANK REDEMPTION 1994 720p/"
    movie(d + "THE.SHAWSHANK.REDEMPTION.1994.720p.BRRIP.X264.mp4", "720", "shawshank",
          note="ALL CAPS, no .nfo")
    sub(d + "Subs/English.srt", "shawshank", "en", note="Subs/ folder")
    art(d + "folder.jpg", 205, 300, "shawshank", "poster")
    d = "The Godfather Part II (1974)/"
    for part in (1, 2):
        g.video(M + d + "The.Godfather.Part.II.1974.DVDRip.XviD.CD{}.avi".format(part), "480",
                minutes=101 + part * 0.5, film="godfather2", copy="cd{}".format(part), expect="keep",
                expect_folder=expect_folder("godfather2"),
                note="multi-part movie (CD1 + CD2): ONE movie, both parts stay together")
    movie("Night of the Living Dead (1968) 360p/Night.of.the.Living.Dead.1968.360p.mp4", "360", "notld",
          note="very low quality (640x360), the only copy: flag it, do not remove it")
    d = "Avatar (2009) [1080p]/"
    g.random_bytes(M + d + "Avatar.2009.1080p.BluRay.x264.mkv", 3 * MB + 1234, "broken", film="avatar",
                   expect="flag", note="random bytes: unreadable/damaged file, the only copy (flag, keep)")
    nfo(d + "Avatar.2009.1080p.BluRay.x264.nfo", "avatar")

    # --- Interstellar: same quality twice, different bit rate ---------------------------
    d = "Interstellar (2014)/"
    movie(d + "Interstellar (2014).mkv", "1080", "interstellar", q="hi", copy="1080p-hi",
          note="higher bit rate 1080p copy: keep")
    nfo(d + "Interstellar (2014).nfo", "interstellar")
    d = "Interstellar.2014.1080p.BluRay.x264.DTS-FGT/"
    movie(d + "Interstellar.2014.1080p.BluRay.x264.DTS-FGT.mkv", "1080", "interstellar", q="lo",
          minutes_delta=0.15, expect="holding", copy="1080p-lo",
          note="same 1080p quality, much lower bit rate: the duplicate to remove")
    nfo(d + "Interstellar.2014.1080p.BluRay.x264.DTS-FGT.nfo", "interstellar")
    g.data(M + d + "Torrent Downloaded From ExtraTorrent.cc.txt", "Torrent Downloaded From ExtraTorrent.cc\r\n",
           "junk", expect="holding")

    # --- Top Gun: collection with an IMAX edition --------------------------------------
    TG = "Top Gun"
    d = "Top Gun (1986) 1080p/"
    movie(d + "Top Gun (1986) 1080p.mkv", "1080s", "topgun", collection=TG)
    nfo(d + "Top Gun (1986) 1080p.nfo", "topgun")
    d = "Top Gun - Maverick - IMAX (2022) 2160p/"
    s = "Top.Gun.Maverick.2022.IMAX.2160p.WEB-DL.x265.10bit.HDR.DDP5.1"
    movie(d + s + ".mkv", "2160", "maverick", audio="6ch", collection=TG, edition="IMAX",
          note="IMAX edition, the only copy")
    nfo(d + s + ".nfo", "maverick", edition="IMAX")

    # --- names that do not match the film ---------------------------------------------
    movie("Fast and Furious 7 1080p/Furious.7.2015.1080p.BluRay.x264.mkv", "1080s", "furious7",
          note="folder says 'Fast and Furious 7' (no year), file says 'Furious 7 2015'")
    d = "X Men 2 (2003) 1080p/"
    movie(d + "X2.2003.1080p.BluRay.x264.mkv", "1080s", "x2",
          note="folder 'X Men 2', real title X2; X-Men set has only this film here (no collection folder)")
    nfo(d + "X2.2003.1080p.BluRay.x264.nfo", "x2")

    # --- several films in one folder ------------------------------------------------------
    LK = "The Lion King"
    d = "Lion King the Trilogy 1-3/"
    movie(d + "The Lion King 1994.mkv", "1080", "lk1", collection=LK,
          note="three different films share one folder")
    movie(d + "The Lion King 2 Simbas Pride 1998.mkv", "480", "lk2", collection=LK)
    movie(d + "The Lion King 1 and a Half 2004.mkv", "720", "lk3", collection=LK)

    # --- leftovers, downloads, empty, hidden -----------------------------------------------
    d = "The Martian (2015) [720p] [YTS.MX]/"
    s = "The.Martian.2015.720p.BluRay.x264-[YTS.MX]"
    g.srt(M + d + s + ".srt", "The Martian", film="martian", expect="holding",
          note="leftover folder: no movie, only a subtitle, artwork and junk -> whole folder to holding")
    g.image(M + d + s + "-poster.jpg", 206, 300, film="martian", expect="holding")
    junk(d + "www.YTS.MX.jpg", b"\xff\xd8\xff\xe0 YTS banner placeholder 5 \xff\xd9")
    junk(d + "YTSProxies.com.txt", YTS_PROXIES + "\r\n\r\n\r\n")
    g.random_bytes(M + "Pending Files/Dune.Part.Two.2024.2160p.WEB-DL.x265.10bit.HDR.DDP5.1.mkv.part",
                   4 * MB + 77, "partial", expect="leave",
                   note="unfinished download in 'Pending Files': never touch")
    g.random_bytes(M + ".deletedByTMM/Old Movie (1999)/Old.Movie.1999.mkv", MB + 5, "skipped",
                   expect="leave", note="tinyMediaManager trash: skip, report its size")
    g.empty_dir(M + "Get Hard (2015)", expect="holding_or_remove",
                note="empty folder: nothing in it (should be cleaned up)")

    # --- junk in the root ------------------------------------------------------------------
    g.data(M + ".DS_Store", DS_STORE, "system", expect="holding")
    junk("www.YTS.MX.jpg", b"\xff\xd8\xff\xe0 YTS banner placeholder root \xff\xd9")
    junk("Visit YTS for more movies.url", URL_FILE, note=".url shortcut")
    g.data(M + "the dark knight (2008)/.DS_Store", DS_STORE + b"\x00", "system", expect="holding")


# ---------------------------------------------------------------------------
# the TV library
# ---------------------------------------------------------------------------

SHOWS = {
    # key: title, year, tvdb, imdb, tmdb, tvmaze
    "bb": ("Breaking Bad", 2008, 81189, "tt0903747", 1396, 169),
    "office": ("The Office (US)", 2005, 73244, "tt0386676", 2316, 526),
    "daily": ("The Daily Show", 1996, 71256, "tt0115147", 2224, 249),
    "sev": ("Severance", 2022, 371980, "tt11280740", 95396, 44933),
    "dw": ("Doctor Who", 2005, 78804, "tt0436992", 57243, 210),
}
EPISODES = {
    ("bb", 1, 1): "Pilot", ("bb", 1, 2): "Cat's in the Bag...",
    ("bb", 1, 3): "...And the Bag's in the River", ("bb", 1, 4): "Cancer Man",
    ("bb", 1, 5): "Gray Matter", ("bb", 1, 6): "Crazy Handful of Nothin'",
    ("bb", 1, 7): "A No-Rough-Stuff-Type Deal", ("bb", 2, 1): "Seven Thirty-Seven",
    ("bb", 2, 2): "Grilled", ("bb", 0, 1): "Good Cop Bad Cop",
    ("office", 2, 1): "The Dundies", ("office", 2, 2): "Sexual Harassment",
    ("office", 2, 3): "Office Olympics", ("office", 2, 4): "The Fire",
    ("office", 2, 5): "Halloween", ("office", 2, 6): "The Fight", ("office", 2, 7): "The Client",
    ("office", 2, 8): "Performance Review", ("office", 0, 1): "The Accountants",
    ("sev", 1, 1): "Good News About Hell", ("sev", 1, 2): "Half Loop", ("sev", 1, 3): "In Perpetuity",
    ("sev", 1, 4): "The You You Are",
    ("dw", 1, 1): "Rose", ("dw", 1, 2): "The End of the World", ("dw", 1, 3): "The Unquiet Dead",
}


def show_folder(key):
    t, y = SHOWS[key][0], SHOWS[key][1]
    return "{} ({})".format(t, y)


def expect_episode(key, season, eps, ext):
    t = show_folder(key)
    code = "s{:02d}e{:02d}".format(season, eps[0]) + "".join("-e{:02d}".format(e) for e in eps[1:])
    title = " + ".join(EPISODES.get((key, season, e), "") for e in eps).strip(" +")
    name = "{} - {}".format(t, code) + (" - " + title if title else "")
    return "{}/Season {:02d}/{}{}".format(t, season, name, ext)


def build_tv(g):
    T = "TV Shows/"

    def ep(rel, res, key, season, eps, minutes, expect="keep", kind="episode", note=None, **kw):
        ext = os.path.splitext(rel)[1].lower()
        return g.video(T + rel, res, minutes=minutes, kind=kind, show=key, season=season,
                       episodes=list(eps), expect=expect,
                       expect_target=expect_episode(key, season, eps, ext) if expect == "keep" else None,
                       note=note, **kw)

    def junk(rel, content, note=None, kind="junk"):
        return g.data(T + rel, content, kind, expect="holding", note=note)

    def sub(rel, key, season, eps, lang, note=None):
        return g.srt(T + rel, "{} S{:02d}E{:02d} {}".format(SHOWS[key][0], season, eps[0], lang),
                     show=key, season=season, episodes=list(eps), lang=lang, expect="follow", note=note)

    # --- Breaking Bad ---------------------------------------------------------------------
    ep("Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv", "720", "bb", 1, [1], 58,
       note="loose scene file in the TV root")
    ep("breaking bad 1x02.mkv", "720", "bb", 1, [2], 48, note="lowercase, '1x02' numbering, loose")
    ep("Breaking Bad/Season 1/03 - Breaking.Bad.S01E03.And.the.Bags.in.the.River.mkv", "720", "bb", 1, [3], 48,
       note="'03 - ' prefix with S01E03 in the name")
    s = "Breaking Bad/Season 1/Breaking Bad - S01E04 - Cancer Man"
    ep(s + ".mkv", "720", "bb", 1, [4], 48, note="already almost Plex style")
    sub(s + ".en.srt", "bb", 1, [4], "en")
    sub(s + ".es.srt", "bb", 1, [4], "es")
    d = "Breaking Bad/Season 1/Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS/"
    s = "Breaking.Bad.S01E05.Gray.Matter.1080p.BluRay.x264-ROVERS"
    ep(d + s + ".mkv", "1080", "bb", 1, [5], 48, note="episode in its own release folder (nested mess)")
    g.data(T + d + s + ".nfo", SCENE_NFO.format(name=s, imdb="tt1054724"), "nfo", show="bb",
           expect="holding_or_follow", note="scene .nfo text")
    junk(d + "RARBG.txt", RARBG_TXT + "\r\n")
    sub(d + "Subs/2_English.srt", "bb", 1, [5], "en", note="RARBG Subs/ folder")
    g.video(T + d + "Sample/breaking.bad.s01e05.1080p.bluray.x264-rovers.sample.mkv", "1080", seconds=30,
            kind="sample", show="bb", expect="holding", note="sample clip")
    ep("Breaking Bad/Season 1/Breaking.Bad.S01E06.1080p.BluRay.x264-ROVERS.mkv", "1080", "bb", 1, [6], 48,
       note="1080p copy of S01E06: keep")
    ep("Breaking Bad/Season 01/Breaking.Bad.S01E06.720p.HDTV.x264-CTU.mkv", "720", "bb", 1, [6], 48.2,
       expect="holding", note="720p duplicate of S01E06 in a second season folder ('Season 01')")
    ep("Breaking Bad/Season 01/Breaking Bad S01E07.mkv", "720", "bb", 1, [7], 47.5,
       note="'Season 01' and 'Season 1' should become one 'Season 01' folder")
    g.data(T + "Breaking Bad/Season 01/Thumbs.db", THUMBS_DB, "system", expect="holding")
    s = "Breaking Bad/S02/Breaking.Bad.S02E01.Seven.Thirty-Seven.720p.WEB-DL"
    ep(s + ".mkv", "720", "bb", 2, [1], 47, note="season folder called 'S02'")
    sub(s + ".eng.srt", "bb", 2, [1], "en")
    ep("Breaking Bad/S02/Breaking.Bad.S02E02.Grilled.720p.WEB-DL.mkv", "720", "bb", 2, [2], 47)
    ep("Breaking Bad/Specials/Breaking.Bad.S00E01.Good.Cop.Bad.Cop.720p.WEB-DL.mkv", "720", "bb", 0, [1], 4,
       kind="special", pad_mb=(36, 40),
       note="4-minute minisode special (S00E01), under 50 MB: a SPECIAL, not a sample")
    g.video(T + "Breaking Bad/El Camino - A Breaking Bad Movie (2019) 1080p.mkv", "1080", minutes=122,
            kind="not_episode", show="bb", expect="leave",
            note="a MOVIE inside the show folder: not an episode (report it, do not rename it as one)")
    g.image(T + "Breaking Bad/poster.jpg", 200, 300, show="bb", art_type="poster", expect="follow")
    g.image(T + "Breaking Bad/fanart.jpg", 320, 180, show="bb", art_type="fanart", expect="follow")
    g.image(T + "Breaking Bad/Season 1/folder.jpg", 207, 300, show="bb", art_type="season01-poster",
            expect="follow", note="season poster: should become season01-poster.jpg in the show folder")
    g.data(T + "Breaking Bad/tvshow.nfo",
           '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<tvshow>\n  <title>Breaking Bad</title>\n'
           "  <year>2008</year>\n"
           '  <uniqueid default="true" type="tvdb">81189</uniqueid>\n'
           '  <uniqueid default="false" type="imdb">tt0903747</uniqueid>\n'
           '  <uniqueid default="false" type="tmdb">1396</uniqueid>\n</tvshow>\n',
           "nfo", show="bb", expect="follow", note="Kodi/tinyMediaManager tvshow.nfo with ids")
    g.empty_dir(T + "Breaking Bad/Season 3", expect="holding_or_remove", note="empty season folder")

    # --- The Office (US) --------------------------------------------------------------------
    for e, t in ((1, "The.Dundies"), (2, "Sexual.Harassment"), (3, "Office.Olympics"), (4, "The.Fire")):
        s = "The Office (US)/Season 2/The.Office.US.S02E{:02d}.{}.720p.WEB-DL".format(e, t)
        ep(s + ".mkv", "720", "office", 2, [e], 22 + e * 0.1)
        if e in (1, 3):
            sub(s + ".en.srt", "office", 2, [e], "en")
    sub("The Office (US)/Season 2/The.Office.US.S02E03.Office.Olympics.720p.WEB-DL.en.forced.srt",
        "office", 2, [3], "en", note="forced subtitle")
    ep("The Office (US)/Season 2/The Office (US) - S02E05-E06 - Halloween + The Fight.mkv", "720",
       "office", 2, [5, 6], 44, note="multi-episode file: s02e05-e06")
    ep("The Office US S02E07 The Client 1080p.mkv", "1080", "office", 2, [7], 22.5,
       note="loose in the TV root, show name without brackets")
    ep("the office us/season 2/the.office.us.s02e08.performance.review.mkv", "720", "office", 2, [8], 22.6,
       note="second, lowercase folder for the same show: merge into one show folder")
    g.data(T + "the office us/Thumbs.db", THUMBS_DB + b"\x00", "system", expect="holding")
    ep("The Office (US)/Specials/The Office (US) - S00E01 - The Accountants.mkv", "720", "office", 0, [1], 4.5,
       kind="special", pad_mb=(40, 44),
       note="4.5-minute webisode special, under 50 MB: a SPECIAL, not a sample")

    # --- The Daily Show: date-based ---------------------------------------------------------
    for date, rel, res in (
            ("2024-03-15", "The.Daily.Show.2024.03.15.mkv", "720"),
            ("2024-03-18", "The Daily Show/The.Daily.Show.2024.03.18.Jon.Stewart.720p.WEB.h264-EDITH.mkv", "720"),
            ("2024-03-19", "The Daily Show/The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]/"
                           "The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH.mkv", "1080")):
        g.video(T + rel, res, minutes=22 + int(date[-2:]) / 100.0, kind="episode", show="daily",
                air_date=date, expect="keep",
                expect_target="{} - {}".format(show_folder("daily"), date),
                note="date-based daily show: <Show> - {} - <Title>".format(date))
    junk("The Daily Show/The.Daily.Show.2024.03.19.1080p.WEB.h264-EDITH[rarbg]/RARBG_DO_NOT_MIRROR.exe",
         RARBG_EXE + "\r\n")

    # --- Severance: 4K HDR season with a 1080p episode and a damaged file ---------------------
    d = "Severance (2022) Season 1 [2160p]/"
    ep(d + "Severance.S01E01.Good.News.About.Hell.2160p.ATVP.WEB-DL.DDP5.1.HDR.H.265-FLUX.mkv", "2160",
       "sev", 1, [1], 45, audio="6ch", note="4K HEVC 10-bit HDR10")
    ep(d + "Severance.S01E02.Half.Loop.2160p.ATVP.WEB-DL.DDP5.1.HDR.H.265-FLUX.mkv", "2160", "sev", 1, [2], 44,
       audio="6ch")
    ep(d + "Severance.S01E03.In.Perpetuity.1080p.ATVP.WEB-DL.DDP5.1.H.264-FLUX.mkv", "1080", "sev", 1, [3], 43)
    g.random_bytes(T + d + "Severance.S01E04.The.You.You.Are.2160p.ATVP.WEB-DL.DDP5.1.HDR.H.265-FLUX.mkv",
                   2 * MB + 99, "broken", show="sev", season=1, episodes=[4], expect="flag",
                   note="random bytes: damaged episode, the only copy (flag it, keep it)")
    junk(d + "[TGx]Downloaded from torrentgalaxy.to .txt", TGX_TXT)

    # --- Doctor Who (2005): year needed, 'Series 1', SD and a very low quality episode ----------
    d = "Doctor Who (2005)/Series 1/"
    ep(d + "Doctor.Who.2005.S01E01.Rose.DVDRip.XviD.avi", "480", "dw", 1, [1], 45,
       note="'Series 1' folder, the year tells it apart from Doctor Who (1963)")
    ep(d + "Doctor.Who.2005.S01E02.The.End.of.the.World.DVDRip.XviD.avi", "480", "dw", 1, [2], 44.5)
    ep(d + "Doctor.Who.2005.S01E03.The.Unquiet.Dead.360p.mp4", "360", "dw", 1, [3], 44.2,
       note="very low quality (640x360), the only copy: flag it")

    # --- downloads and junk in the TV root -------------------------------------------------------
    g.random_bytes(T + "Pending Files/Severance.S02E01.2160p.ATVP.WEB-DL.mkv.part", 3 * MB + 7, "partial",
                   expect="leave", note="unfinished download: never touch")
    g.data(T + ".DS_Store", DS_STORE + b"\x00\x00", "system", expect="holding")
    junk("[TGx]Downloaded from torrentgalaxy.to .txt", TGX_TXT + "\r\n")
    junk("RARBG.txt", RARBG_TXT + "\r\n\r\n")
    junk("Visit RARBG.url", URL_FILE + "\r\n", note=".url shortcut")


# ---------------------------------------------------------------------------
# Mixed content: TV shows that ended up in the Movies folder (plexfixer.split)
# ---------------------------------------------------------------------------

def build_mixed(g):
    """TV in the Movies folder, plus movies whose names only LOOK like TV.

    The movie scan leaves the TV items alone ("looks like a TV episode") and
    plexfixer.split moves them to the TV folder. Built after the rest, so the
    other items keep their exact sizes. Only with --mixed (MIXED=1 for the shell script)."""
    M = "Movies/"

    def tv(rel, res, season, episode, minutes=24, note=None):
        return g.video(M + rel, res, minutes=minutes, kind="episode", season=season,
                       episodes=[episode], expect="leave", split="tv", note=note)

    # a whole show folder with two season folders
    d = "Fargo (2014)/"
    tv(d + "Season 1/Fargo.S01E01.The.Crocodiles.Dilemma.720p.mkv", "720", 1, 1, minutes=68,
       note="show folder in the Movies folder: plexfixer.split moves the whole folder")
    tv(d + "Season 1/Fargo.S01E02.The.Rooster.Prince.720p.mkv", "720", 1, 2, minutes=52)
    tv(d + "Season 2/Fargo.S02E01.Waiting.for.Dutch.720p.mkv", "720", 2, 1, minutes=60)
    # a season folder
    d = "Ted Lasso Season 1 1080p/"
    tv(d + "Ted.Lasso.S01E01.Pilot.1080p.ATVP.WEB-DL.mkv", "1080s", 1, 1, minutes=30,
       note="a 'Season 1' folder in the Movies folder")
    tv(d + "Ted.Lasso.S01E02.Biscuits.1080p.ATVP.WEB-DL.mkv", "1080s", 1, 2, minutes=31)
    # a loose episode file in the root, with its subtitle
    s = "The.Bear.S01E02.Hands.1080p.HULU.WEB-DL"
    tv(s + ".mkv", "1080s", 1, 2, minutes=29, note="loose S01E02 file in the Movies root")
    g.srt(M + s + ".en.srt", "The Bear S01E02 en", lang="en", expect="leave", split="tv",
          note="moves with the loose episode")
    # a weak marker on a single loose file: split marks it "check" (moves only when included)
    tv("Cosmos.1x03.Sisters.of.the.Sun.mkv", "720", 1, 3, minutes=58,
       note="'1x03' on one file only: split asks first (review)")
    # decoys: real movies with numbers in their names (never TV)
    g.video(M + "Se7en (1995)/Se7en.1995.1080p.BluRay.x264.mkv", "1080s",
            minutes=FILMS["se7en"][4], film="se7en", copy="1080s", expect="keep",
            expect_folder=expect_folder("se7en"), split="movie",
            note="decoy: a number in the title is not a TV episode")
    g.video(M + "2001 A Space Odyssey (1968)/2001.A.Space.Odyssey.1968.1080p.BluRay.mkv", "1080",
            minutes=FILMS["y2001"][4], film="y2001", copy="1080", expect="keep",
            expect_folder=expect_folder("y2001"), split="movie",
            note="decoy: a title that starts with a number")


# ---------------------------------------------------------------------------
# EXPECTED.md
# ---------------------------------------------------------------------------

def write_expected(dest, manifest):
    L = []
    w = L.append
    w("# What a perfect tool should do with this test library\n")
    w("Made by `MacApp/TestRig/make_messy_library.sh` on {}. Every video is a real file that ffprobe"
      " reads with its true picture size and length (a few hundred KB of real video; main videos and"
      " episodes are then padded with sparse zeros to a realistic size, which takes no disk space)."
      " Every file has a different size and the sizes below are exact, so each file can be traced by"
      " size after renames. Copy this library only with `cp -c` (APFS clone), or the copy writes the"
      " padding out for real.\n".format(manifest["created_at"]))
    w("Legend: **keep** = stays in the library (possibly renamed/moved to the target);"
      " **holding** = moved to `_Plex Fixer Holding` (never deleted); **follow** = moves and is"
      " renamed together with its movie/episode; **flag** = report it, do not move it;"
      " **leave** = never touch.\n")
    w("## Movies (`Movies/`)\n")
    w("Target layout (Plex naming, as the engine writes it): `[Collection/]Title (Year)[ {edition-X}]"
      " [quality]/Title (Year)... .ext`. Collections: **Harry Potter** (all 8 films, wherever they"
      " start), **Kung Fu Panda** (2), **Top Gun** (2), **The Lion King** (3, only an online lookup can"
      " know this). The Inception, The Matrix and Interstellar duplicates keep one copy each (4K Inception,"
      " 1080p Matrix, the higher bit rate Interstellar). Gladiator Extended and Alien Director's Cut"
      " are editions, NOT duplicates.\n")
    w("| Item | Size | What a perfect tool does |")
    w("| --- | ---: | --- |")
    for e in manifest["entries"]:
        if not e["rel"].startswith("Movies/"):
            continue
        what = e["expect"]
        if e.get("expect_folder"):
            what += " -> `{}/`".format(e["expect_folder"])
        if e.get("note"):
            what += " - " + e["note"]
        w("| `{}` | {} | {} |".format(e["rel"][len("Movies/"):].replace("|", "\\|"), e["size"], what))
    for d in manifest["dirs"]:
        if d["rel"].startswith("Movies/"):
            w("| `{}/` | (folder) | {} - {} |".format(d["rel"][len("Movies/"):], d["expect"], d.get("note", "")))
    w("\n## TV Shows (`TV Shows/`)\n")
    w("Target layout (contract): `<Show> (<Year>)/Season 01/<Show> (<Year>) - s01e01 - <Episode Title>.ext`,"
      " specials in `Season 00`, multi-episode `s02e05-e06`, daily shows `<Show> - 2024-03-15 - <Title>.ext`,"
      " subtitles `<episode stem>.en.srt`, show art `poster.jpg`/`fanart.jpg`, season art"
      " `season01-poster.jpg`. Breaking Bad: `Season 1`, `Season 01`, `S02`, `Specials` and the loose"
      " root files all end up in one `Breaking Bad (2008)` folder; `The Office (US)`, `the office us`"
      " and the loose root file end up in one `The Office (US) (2005)` folder.\n")
    w("| Item | Size | What a perfect tool does |")
    w("| --- | ---: | --- |")
    for e in manifest["entries"]:
        if not e["rel"].startswith("TV Shows/"):
            continue
        what = e["expect"]
        if e.get("expect_target"):
            what += " -> `{}`".format(e["expect_target"])
        if e.get("note"):
            what += " - " + e["note"]
        w("| `{}` | {} | {} |".format(e["rel"][len("TV Shows/"):].replace("|", "\\|"), e["size"], what))
    for d in manifest["dirs"]:
        if d["rel"].startswith("TV Shows/"):
            w("| `{}/` | (folder) | {} - {} |".format(d["rel"][len("TV Shows/"):], d["expect"], d.get("note", "")))
    w("")
    with open(os.path.join(dest, "EXPECTED.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a messy Plex test library with real tiny videos.")
    ap.add_argument("dest", help="folder to create (gets Movies/ and 'TV Shows/')")
    ap.add_argument("--cache", required=True, help="folder for the cached base clips")
    ap.add_argument("--no-pad", action="store_true",
                    help="no sparse padding: videos stay a few hundred KB (the engine then flags"
                         " every movie as a 'tiny_video')")
    ap.add_argument("--replace", action="store_true",
                    help="replace DEST if it is an earlier test-rig library (has the .testrig marker)")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--movies-only", action="store_true")
    grp.add_argument("--tv-only", action="store_true")
    ap.add_argument("--mixed", action="store_true",
                    help="also put TV shows (and decoy movies) into Movies/, for plexfixer.split"
                         " (off by default: the movie round trip's findings would list the TV)")
    args = ap.parse_args(argv)

    dest = os.path.abspath(args.dest)
    real = os.path.realpath(dest)
    if real.startswith("/Volumes/") or dest.startswith("/Volumes/"):
        sys.exit("Refusing: {} is under /Volumes (the real library lives there).".format(dest))
    if is_inside(dest, PROJECT) or is_inside(PROJECT, dest):
        sys.exit("Refusing: {} is inside (or contains) the Plex Fixer project folder.".format(dest))
    if real in ("/", os.path.realpath(os.path.expanduser("~"))):
        sys.exit("Refusing: {} is not a test folder.".format(dest))
    if os.path.exists(dest) and os.listdir(dest):
        if not args.replace:
            sys.exit("{} already exists and is not empty. Use --replace to rebuild a test-rig library."
                     .format(dest))
        if not os.path.isfile(os.path.join(dest, MARKER)):
            sys.exit("Refusing to replace {}: it has no {} marker, so it was not made by the test rig."
                     .format(dest, MARKER))
        shutil.rmtree(dest)
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, MARKER), "w") as fh:
        fh.write("made by MacApp/TestRig/messy_library.py\n")

    ffmpeg = find_tool(FFMPEG_CANDIDATES, "ffmpeg")
    ffprobe = find_tool(FFPROBE_CANDIDATES, "ffprobe")
    t0 = time.time()
    g = Gen(dest, os.path.abspath(args.cache), ffmpeg, ffprobe, pad=not args.no_pad)
    if not args.tv_only:
        os.makedirs(os.path.join(dest, "Movies"), exist_ok=True)
        build_movies(g)
    if not args.movies_only:
        os.makedirs(os.path.join(dest, "TV Shows"), exist_ok=True)
        build_tv(g)
    if args.mixed and not args.tv_only:
        build_mixed(g)
    g.measure()
    by_film = {}
    for e in g.entries:
        if e["kind"] == "video" and e.get("film") and e.get("duration_s") and e.get("copy") not in (
                "extended", "dc", "cd1", "cd2"):
            by_film.setdefault(e["film"], []).append(e["duration_s"])
    for film, ds in sorted(by_film.items()):
        if len(ds) > 1 and max(ds) - min(ds) > 40:
            print("WARNING: copies of {} differ by {:.0f} s in length (the engine wants them within 60 s"
                  " to remove one without asking)".format(film, max(ds) - min(ds)))
    manifest = {"kind": "testrig-manifest", "version": VERSION,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "dest": dest,
                "films": {k: {"title": v[0], "year": v[1], "imdb": v[2], "tmdb": v[3], "runtime": v[4],
                              "collection": v[5]} for k, v in FILMS.items()},
                "shows": {k: {"title": v[0], "year": v[1], "tvdb": v[2], "imdb": v[3], "tmdb": v[4],
                              "tvmaze": v[5]} for k, v in SHOWS.items()},
                "entries": g.entries, "dirs": g.dirs}
    with open(os.path.join(dest, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1, ensure_ascii=False)
    write_expected(dest, manifest)
    videos = [e for e in g.entries if e["kind"] in ("video", "sample", "extra", "episode", "special",
                                                    "not_episode")]
    total = sum(e["size"] for e in g.entries)
    on_disk = sum(e.get("encoded_bytes", e["size"]) for e in g.entries)
    print("Made {} files ({} real videos) in {:.1f} s with {} ffmpeg runs: {:.0f} MB apparent size,"
          " about {:.1f} MB on disk (sparse padding{}).".format(
              len(g.entries), len(videos), time.time() - t0, g.ffmpeg_calls, total / MB, on_disk / MB,
              "" if g.pad else " off"))
    if g.pad:
        print("  Note: copy this library only with 'cp -c' (APFS clone) or the copy fills the"
              " padding with real zeros ({:.1f} GB).".format(total / 1024.0 / MB))
    for sub in ("Movies", "TV Shows"):
        if os.path.isdir(os.path.join(dest, sub)):
            print("  " + os.path.join(dest, sub))
    print("  " + os.path.join(dest, "EXPECTED.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
