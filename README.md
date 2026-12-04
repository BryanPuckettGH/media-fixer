<p align="center">
  <img src="MacApp/Packaging/AppIcon-1024.png" width="128" alt="Media Fixer icon">
</p>

<h1 align="center">Media Fixer</h1>

<p align="center">Tidy your messy movie and TV folders for Plex, Jellyfin, Emby, Kodi or Infuse — safely, with one click.</p>

<p align="center">
  <img src="https://img.shields.io/badge/macOS-14%2B-blue" alt="macOS 14+">
  <img src="https://img.shields.io/badge/Apple%20silicon%20%7C%20Intel-blue" alt="Apple silicon or Intel">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license">
  <img src="https://img.shields.io/badge/price-free-brightgreen" alt="Free">
</p>

<p align="center">
  <img src="docs/screenshots/overview.png" alt="Media Fixer's overview after a scan" width="860">
</p>

| | |
| :---: | :---: |
| ![Duplicates](docs/screenshots/duplicates.png)<br>**Duplicates**: which copy is kept, and why | ![Rename & Organize](docs/screenshots/rename.png)<br>**Rename & Organize**: old and new names side by side |
| ![Collections](docs/screenshots/collections.png)<br>**Collections**: series folders like `Harry Potter/` | ![Clean-up](docs/screenshots/cleanup.png)<br>**Clean-up**: junk, samples and leftovers, each with a tick box |
| ![Library Stats](docs/screenshots/library-stats.png)<br>**Library Stats**: what you have, highlights and space hogs | ![Missing Episodes](docs/screenshots/tv-missing-episodes.png)<br>**TV: Missing Episodes**: aired episodes you don't have yet |
| ![Settings](docs/screenshots/settings.png)<br>**Settings**: tell your media server to rescan after each fix | |

Media Fixer is a free Mac app that finds duplicate copies, junk and sample files, files that won't
play and messy names in your movie and TV library. It supports **Plex, Jellyfin, Emby, Kodi and
Infuse**, or plain tidy names for any other player: on first launch you choose **Optimize for**
and Media Fixer names folders, editions and ID tags the way that player reads them. It shows you a
plan and changes nothing until you say so. Nothing is ever deleted, and every change it makes to
your files can be undone.

New in 2.1: **Add New Downloads** files finished downloads into your library with the same tidy
names, Media Fixer can **ask your media server to rescan** after each fix, and there are **Library
Stats**, a **check for damaged videos**, **Missing Episodes** for TV, **info files (.nfo)** for
Kodi, Jellyfin and Emby, an **update check**, and a smaller download made for your Mac's chip. See
the [changelog](CHANGELOG.md).

Made by Bryan at South Florida Media.

---

## Install

**One line in Terminal** (downloads the latest release for your Mac's chip, checks it against
GitHub's checksum and puts it in `/Applications`; an older copy goes to the Trash)

```sh
curl -fsSL https://southflmedia.com/mediafixer/install.sh | bash
```

**Homebrew**

```sh
brew install --cask bryanpuckettgh/tap/media-fixer
```

**Download**: from the [latest release](https://github.com/BryanPuckettGH/media-fixer/releases/latest)
get the disk image for your Mac's chip:

| Your Mac | File | Size |
| --- | --- | --- |
| Apple silicon (M1 and later) | `Media-Fixer-arm64.dmg` | about 33 MB |
| Intel | `Media-Fixer-x86_64.dmg` | about 40 MB |
| Not sure | `Media-Fixer.dmg` (works on both) | about 68 MB |

To check, choose **Apple menu > About This Mac**: a Mac with Apple silicon lists a **Chip** (such
as Apple M2), an Intel Mac lists a **Processor**.

Open the disk image and **drag Media Fixer onto Applications before you open it**. Opened straight from the disk image or from Downloads, macOS runs it from a
hidden temporary copy (App Translocation), and it may ask for the same permissions again and again.

### Opening it the first time

Media Fixer is not from the App Store, so macOS may block it the first time. You only do this once.

- **macOS 15 and later:** open Media Fixer once and click **Done** when macOS refuses. Then go to
  **System Settings > Privacy & Security**, click **Open Anyway** and confirm.
- **macOS 14:** right-click Media Fixer, choose **Open**, then **Open** again.

When it first opens a network or external drive, macOS asks for permission. Click **Allow**.

### What your Mac needs

| | |
| --- | --- |
| **macOS 14 (Sonoma) or newer**, Apple silicon or Intel | Nothing else. Python and ffprobe (which measures the real picture quality of each video) come inside the app. |
| **ffmpeg** (optional) | `brew install ffmpeg`. Only the deep check for damaged videos needs it. |

### Updates

Media Fixer checks GitHub for a newer version at most once a day (**Media Fixer > Check for
Updates…** checks now; you can turn the daily check off in Settings). It only asks which version is
newest, and sends nothing about you or your library. When there is one it shows what is new and
can download the disk image for your Mac to your Downloads folder, checked against GitHub's
checksum. You then quit Media Fixer and drag the new one onto Applications.

---

## Before → after

<table>
<tr><th>Your Movies folder today</th><th>After Clean Up and Rename & Organize</th></tr>
<tr>
<td>

```
Movies/
├── Harry Potter/
│   ├── Harry.Potter.and.the.Chamber.of
│   │   .Secrets.2002.1080p.BluRay.x264.mp4
│   ├── Harry.Potter.and.the.Chamber.of
│   │   .Secrets.2002.1080p.BluRay.x264.en.srt
│   └── Harry.Potter.and.the.Prisoner.of
│       .Azkaban.2004.1080p.BluRay.x264.mp4
├── Blade.Runner.1982.Directors.Cut.2160p
│   .UHD.BluRay.x265-GRP/
│   ├── Blade.Runner...x265-GRP.mkv
│   ├── Blade.Runner...x265-GRP-sample.mkv
│   └── RARBG.txt
└── The Matrix (1999) [1080p] [BluRay] [YTS.MX]/
    ├── The.Matrix.1999.1080p.BluRay.x264-[YTS.MX].mp4
    ├── The.Matrix.1999.1080p.BluRay.x264-[YTS.MX].en.srt
    └── www.YTS.MX.jpg
```

</td>
<td>

```
Movies/
├── Harry Potter/
│   ├── Harry Potter and the Chamber of Secrets (2002) [1080p]/
│   │   ├── Harry Potter and the Chamber of Secrets (2002) [1080p].mp4
│   │   └── Harry Potter and the Chamber of Secrets (2002) [1080p].en.srt
│   └── Harry Potter and the Prisoner of Azkaban (2004) [1080p]/
│       └── Harry Potter and the Prisoner of Azkaban (2004) [1080p].mp4
├── Blade Runner (1982) {edition-Director's Cut} [4K]/
│   └── Blade Runner (1982) {edition-Director's Cut} [4K].mkv
└── The Matrix (1999) [1080p]/
    ├── The Matrix (1999) [1080p].mp4
    └── The Matrix (1999) [1080p].en.srt

_Plex Fixer Holding/      ← the sample clip, RARBG.txt
                            and www.YTS.MX.jpg, kept for undo
```

</td>
</tr>
</table>

TV shows get the standard TV naming:

```
Band.of.Brothers.S01E01.Currahee.1080p.mkv   →   Band of Brothers (2001)/Season 01/
                                                     Band of Brothers (2001) - s01e01 - Currahee [1080p].mkv
```

The quality tag at the end (`[4K HDR]`, `[4K]`, `[1080p HDR]`, `[1080p]`, `[720p]`, `[SD]`) comes
from measuring the video. Your media server ignores it, and you can turn it off.

---

## What it does

| | |
| --- | --- |
| **Duplicates** | Finds the same movie or episode more than once and keeps the best copy (or the smallest, if you prefer). It says why in plain words. |
| **Junk and samples** | Download leftovers, sample clips and folders with no movie left in them go to a holding folder. |
| **Problem files** | Lists very low quality videos and files that won't open, often unfinished downloads. |
| **Clean names** | `Title (Year)` folders and files, edition tags (`{edition-Extended}` for Plex and Infuse, `- Extended` at the end of the file name for Jellyfin, Emby and Kodi), subtitles with language codes, standard artwork names. |
| **Collections** | Puts the movies of a series together, like `Harry Potter/`, when you have at least two. |
| **TV shows** | `Show (Year)/Season 01/Show (Year) - s01e01 - Title.mkv`, specials in `Season 00`, double episodes as `s01e01-e02`. |
| **4K and 1080p** | Keeps the 4K copy, or keeps both as "versions" in one folder: `Avatar (2009) - 4K HDR.mkv` and `Avatar (2009) - 1080p.mkv`. |
| **Online lookup** | Optional. Identifies hard-to-read names for free (IMDb suggestions, Cinemeta, Wikidata, TVmaze) or with your own TMDB key. |
| **Artwork** | **Download Missing Artwork…** (Library menu) adds missing posters, backgrounds and clear logos. It only adds new files, never replaces a picture you have. |

### New in 2.1

| | |
| --- | --- |
| **Add New Downloads** | **File > Add New Downloads…** or the Welcome screen. Pick your downloads folder: finished movie downloads get the same tidy names and go into your movie library. From the same drive they are moved; from another drive they are copied and checked first, and the originals go to the holding folder on that drive. You see a preview first, tick what to add, and can undo it in **History & Undo**. Movies only; unfinished downloads and sample clips stay where they are. |
| **Media server rescan** | Settings > General > **Media server**: set up Plex, Jellyfin, Emby or Kodi (off until you turn it on). After each fix Media Fixer asks it to rescan, or you press the button in the window that shows the result. With Plex you can then **Empty Trash in Plex**, after a warning. The Plex token, Jellyfin or Emby API key, or Kodi password is kept in your Keychain. |
| **Info files (.nfo)** | **File > Write Info Files (.nfo)…** for Kodi, Jellyfin and Emby (Plex doesn't use them). Writes an `.nfo` with the movie's IMDb or TMDB ID next to tidied movies. New files only, never overwrites one, undoable. |
| **Library Stats** | How many movies and hours you have, video and sound formats, HDR, movies by decade, the biggest files, space hogs and movies worth upgrading, plus a few highlights. Read-only. |
| **Damaged videos** | **Check for Damaged Videos** (Quality) plays a few seconds from the start, middle and end of every movie to find broken or incomplete downloads. Read-only. Needs ffmpeg (`brew install ffmpeg`). |
| **TV: Missing Episodes** | Compares your shows with TVmaze's free episode lists and lists aired episodes you don't have, only when you press the button (online lookup must be on). Read-only. |
| **TV: Needs Attention** | Episodes Media Fixer isn't sure about wait here. Approve them one by one; the rest stay as they are. |
| **TV in your Movies folder** | Needs Attention offers to move TV episodes that sit in your Movies folder into your TV folder (same drive), in one undoable step. |
| **Update check** | Asks GitHub once a day whether a newer version is out (see [Updates](#updates)). |

### How to use it

1. Open Media Fixer and drop your **Movies** or **TV Shows** folder on the window (or click
   **Choose Folder…**). Pick the folder your library uses.
2. Check that it says **Movies** or **TV Shows**, then click **Scan Movies** (or **Scan TV Shows**). A scan only reads.
3. Look through the results. Untick anything you want left alone.
4. Click **Clean Up…**, **Rename & Organize…** or **Fix Everything…**. For a TV folder there is
   one fix, **Fix Everything…**. **Show Exactly What Will Happen…** lists every item first.
5. Rescan the library in your media server (in Plex: **Scan Library Files**), or let Media Fixer
   do it for you (Settings > General > **Media server**). Changed your mind? Open **History & Undo**.

More about each screen is in the [Mac app guide](docs/MAC-APP-GUIDE.md).

> **Safe by design**
>
> - **A scan only reads.** Nothing in your library is created, changed, moved or deleted.
> - **Nothing is deleted.** Removed items go to `_Plex Fixer Holding` next to your library, on the
>   same drive. You empty it yourself when you are happy.
> - **You see everything first.** Every fix shows its full list and waits for you.
> - **Nothing is overwritten.** Each item is checked again just before it moves. Anything changed
>   or in the way is left alone.
> - **When in doubt, it leaves it alone.** Unsure duplicates wait for your OK. A movie you have only
>   once is never removed. Unfinished downloads are never touched.
> - **Everything can be undone.** Clean-ups, renames, new downloads, artwork, info files and TV
>   moves each keep an undo list, written before each change. Running undo twice is harmless.
>   A few things can't be undone in Media Fixer, and each asks first: **Move to Trash…** (on a
>   movie, or on a finished fix in History) puts it in your Mac's Trash, and **Empty Trash in Plex**
>   makes Plex forget movies whose files are gone.

---

## Settings

**Media Fixer > Settings…** Changes apply to the next scan.

| Setting | Choices (normal first) | Command line |
| --- | --- | --- |
| When a movie is there twice, keep | Highest quality, Lowest quality that is still OK, Smallest file | `--keep highest\|lowest\|smallest` |
| With a 4K and a 1080p copy | Ask me, Keep only the 4K copy, Keep both | (none), `--4k-only`, `--keep-1080p-with-4k` |
| Minimum quality | 480p (also 360p, 576p, 720p) | `--min-quality 480` |
| Add the picture quality to names | On, Off | `--no-quality-tags` |
| Optimize for | Plex, Jellyfin, Emby, Kodi, Infuse, Just tidy | `--target plex\|jellyfin\|emby\|kodi\|infuse\|generic` |
| ID in folder names | None, IMDb, TMDB (written as `{imdb-tt…}` for Plex and Infuse, `[imdbid-tt…]` for Jellyfin and Emby; Kodi and plain tidy write none) | `--id-tag none\|imdb\|tmdb` |
| Group series in collection folders | On, when a series has at least 2 movies | `--no-collections`, `--collection-min N` |
| Add episode titles to file names (TV) | On, Off | `plexfixer.tv scan --no-episode-titles` |
| TVDB ID in show folder names (TV) | None, TVDB (`{tvdb-…}` or `[tvdbid-…]`, as above) | `plexfixer.tv scan --id-tag tvdb --target …` |
| Look up movies online | Off; Automatic, Free, TMDB | `--online`, `--online-source auto\|free\|tmdb` |
| Check every video file with ffprobe | On, Off | `--no-probe` |
| Connect to my media server | Off; Plex, Jellyfin, Emby or Kodi, its address and token or API key, rescan automatically after each fix | `python3 -m plexfixer.plexserver refresh` |
| Check for updates automatically | On, Off | (none) |

---

## FAQ

<details>
<summary><b>Is anything deleted?</b></summary>

No. Everything Media Fixer removes goes into `_Plex Fixer Holding`, next to your library folder.
Each fix has its own dated folder there, with its undo list. Media Fixer never empties it on its
own. When you are happy, pick a finished fix in **History & Undo** and choose **Move to Trash…**
(it asks first), or drag the folders you no longer need to the Trash yourself. Once a folder is
gone, that fix can't be undone.
</details>

<details>
<summary><b>Will my media server lose my watched status?</b></summary>

Normally not. A media server sees a renamed movie as removed and added again, matches it again by
name and year, and the watched status usually comes back. Two exceptions: posters you picked by hand may need
picking again, and a movie that gets an edition tag for the first time becomes a new item.
In Plex, use **Empty Trash** only after your movies show up again.
</details>

<details>
<summary><b>How do I undo a fix?</b></summary>

Open **History & Undo**, pick the fix and click **Undo**. Undo the newest one first. Undo puts
moved things back and gives renamed files their old names. History lists every kind of run: fixes,
new downloads, artwork, info files and TV shows moved out of the Movies folder.
</details>

<details>
<summary><b>Why wasn't a movie renamed, or a duplicate removed?</b></summary>

Media Fixer wasn't sure. A movie it can't identify keeps its name. Duplicates matched only by name,
copies of different lengths, and a 4K copy next to a 1080p copy wait under "needs a look". Turn on
the online lookup and scan again, choose a 4K setting, or add a correction to `fixes.json` (below).
</details>

<details>
<summary><b>Do collection folders like <code>Harry Potter/</code> work in my media server?</b></summary>

Yes, movies inside them scan normally, because each movie keeps its own folder. The folders are
for you in Finder: media servers build their own collections. (In Plex, set the movie library's
**Minimum automatic collection size** to 2 to match them.) Collection folders are never used for
TV, where each show must sit directly in the TV folder.
</details>

<details>
<summary><b>What does the online lookup send?</b></summary>

It is off until you turn it on. Then it sends only the titles, years and ID numbers it is looking
up. The answers are kept on your Mac. It uses an answer only when it is sure.
</details>

<details>
<summary><b>How do I correct a movie by hand (fixes.json)?</b></summary>

Put your own `fixes.json` in `~/Library/Application Support/Media Fixer/`
(**Settings > Advanced > Show fixes.json**). It is personal and not part of this repository.
Movies are found by the size in bytes of their video file, which stays the same after a rename.
A made-up example:

```json
{
  "movies": [
    {"size": 2147483648, "title": "The Right Title", "year": 2004, "imdb": "tt0123456",
     "collection": "Some Series", "edition": null, "why": "the .nfo was for another film"}
  ],
  "collections": {"Some Series Collection": "Some Series"},
  "remove": [{"size": 1503238553, "keep_size": 8589934592, "why": "I only want the 4K copy"}],
  "to_holding": [{"path": "Old Download Folder", "why": "no movie left in it"}],
  "leave_alone": [{"size": 734003200, "why": "a home video; keep its name"}]
}
```

A fix that matches no movie does nothing, and the scan's summary lists it.
</details>

<details>
<summary><b>Where does Media Fixer keep its own files?</b></summary>

In `~/Library/Application Support/Media Fixer/`: `reports/` (one folder per scan, with
`report.html`, `duplicates.csv` and `plan.json`; TV scans hold `tv-plan.json`), `reports/.cache/`,
`logs/`, `fixes.json` and `config.local.json` (your API keys; keep it private). Nothing is written
into your movie folder.
</details>

<details>
<summary><b>Something went wrong. What now?</b></summary>

- **"The library folder can't be found right now."** Open the drive in Finder, then try again.
- **Can't read a network drive:** System Settings > Privacy & Security > Files & Folders > Media
  Fixer > turn on **Network Volumes**.
- **"The holding folder would be inside the movie folder."** Your movies sit at the very top of a
  drive. Move them into a folder on that drive and point your media server and Media Fixer at it.
- **Many files "could not be read":** unfinished downloads, or the drive dropped out. Scan again,
  with fewer files at once (**Settings > Checking Files**).
- **A fix stopped part-way:** the drive stopped answering. What was done is on the undo list.
  Reconnect, scan again and fix again.
- **Your media server shows the removed copies:** its library points at the folder above your
  movie folder. Point it at the movie folder itself.
- Anything else: the message says what happened, and **Show Details** opens the log.
</details>

---

## Command line

<details>
<summary><b>For power users: the engine from Terminal</b></summary>

The engine is plain Python 3.9+ (standard library only, nothing to install with pip).

```sh
git clone https://github.com/BryanPuckettGH/media-fixer.git && cd media-fixer
python3 -m plexfixer scan "/Volumes/Media/Movies"              # read-only; opens report.html
python3 -m plexfixer apply "reports/<date>"                   # preview the clean-up
python3 -m plexfixer apply "reports/<date>" --yes             # move duplicates, junk, samples to holding
python3 -m plexfixer scan "/Volumes/Media/Movies"              # scan again
python3 -m plexfixer tidy "reports/<new date>" --yes          # rename and organize
python3 -m plexfixer history "/Volumes/Media/Movies"           # earlier runs, newest first
python3 -m plexfixer undo "/Volumes/Media/_Plex Fixer Holding/<run>" --yes
```

Without `--yes`, `apply`, `tidy` and `undo` only show what they would do.

**Scan options:** `--keep highest|lowest|smallest`, `--keep-1080p-with-4k` or `--4k-only`,
`--min-quality 360|480|576|720`, `--no-quality-tags`, `--id-tag none|imdb|tmdb`,
`--target plex|jellyfin|emby|kodi|infuse|generic`, `--no-collections`, `--collection-min N`, `--online`, `--online-source auto|tmdb|free`,
`--no-probe`, `--ffprobe PATH`, `--workers N` (normally 8), `--fixes FILE` or `--no-fixes`,
`--out DIR`, `--cache-dir DIR`, `--no-open`, `--quiet`.

**Apply:** `--limit N`, `--only duplicate|junk|sample|leftover`, `--no-subtitle-copy`,
`--exclude FILE` (a JSON list of movie ids or paths from `plan.json` to leave alone).
**Tidy:** `--limit N`, `--leave-alone FILE`. **Undo:** `--library DIR` if the drive was renamed.
**History:** `--json`.

**TV shows:**

```sh
python3 -m plexfixer.tv scan "/Volumes/Media/TV Shows"    # writes reports/<date> tv/tv-plan.json
python3 -m plexfixer.tv apply "reports/<date> tv" --yes
python3 -m plexfixer.tv undo "<run folder>" --yes
```

TV scan options: `--keep`, `--online` (TVmaze, free), `--no-episode-titles`, `--no-quality-tags`,
`--id-tag none|tvdb`, `--target plex|jellyfin|emby|kodi|infuse|generic`, `--no-probe`, `--ffprobe PATH`, `--out DIR`. Apply: `--exclude FILE`,
`--approve FILE` (review items to do as well).

**More tools** (the app runs these for you; add `--help` to each):

| Command | What it does |
| --- | --- |
| `python3 -m plexfixer.intake scan "<downloads>" --library "<movies>"` | Add New Downloads: plans tidy names for finished movie downloads. Then `intake apply "<report>" --yes`, `intake undo "<run>"`. |
| `python3 -m plexfixer.nfo_write fetch "<report>"` | Writes `.nfo` info files for Kodi, Jellyfin and Emby. New files only; `--yes` to do it, `nfo_write undo "<run>"`. |
| `python3 -m plexfixer.plexserver refresh "<library folder>"` | Asks your media server to rescan (`--server plex\|jellyfin\|emby\|kodi`, `--empty-trash` for Plex). `check` tests the connection. |
| `python3 -m plexfixer.artwork fetch "<report>"` | Downloads missing posters, backgrounds and clear logos. Adds new files only; `--yes` to do it, `artwork undo "<run>"` to take them back out. |
| `python3 -m plexfixer.split scan "<movies>" --tv-dest "<TV folder>"` | Moves TV shows out of a movie folder into the TV folder (same drive). Then `split apply`, `split undo`. |
| `python3 -m plexfixer.health check "<report>"` | Deep check for damaged videos: plays the start, middle and end of each with ffmpeg. Read-only. |
| `python3 -m plexfixer.insights "<report>"` | Library numbers: space, quality, codecs, biggest files, upgrade ideas. Read-only. |
| `python3 -m plexfixer.episodes_missing "<TV report>"` | Aired episodes you don't have, from TVmaze. Read-only. |

**Files and settings:** reports go to `reports/` in the project folder. Set `PLEXFIXER_HOME`
(or `--home DIR`) to use another folder, for example the app's, so both share reports,
`fixes.json` and `config.local.json`:

```sh
export PLEXFIXER_HOME="$HOME/Library/Application Support/Media Fixer"
```

API keys go in `config.local.json` (`"tmdb_api_key"`, `"fanart_api_key"`) or in
`PLEXFIXER_TMDB_KEY` / `PLEXFIXER_FANART_KEY`. Save a default 4K choice with
`{"four_k": "4k-only"}` or `"keep-both"`.

**For scripts:** `--json-progress` prints only JSON event lines on stdout (`phase`, `progress`,
`log`, `done`, `error`). Exit codes: 0 done, 1 unexpected problem, 2 wrong folder or option,
3 ffprobe not found, 130 stopped with Control-C. `PLEXFIXER_DEBUG=1` shows technical details.
</details>

<details>
<summary><b>For developers</b></summary>

- `plexfixer/` is the engine and `plexfixer/tv/` handles TV shows. `MacApp/` holds the SwiftUI app
  (macOS 14+, no third-party packages). The app runs the bundled engine and never moves files itself.
- Python tests: `python3 -B -m unittest discover -s tests -t .` (more than 1,300 tests). Tests that need ffmpeg or a private file listing are skipped without them.
- Swift tests: `swift test --package-path MacApp --scratch-path "$TMPDIR/plexfixer-build"`.
- Build the app (Xcode or Command Line Tools with Swift 6). The build bundles the project's
  `fixes.json` as new users' starting file, so use an empty one, never your personal file:

  ```sh
  [ -f fixes.json ] || echo '{}' > fixes.json
  bash MacApp/scripts/build-app.sh --install --dmg      # makes dist/Media-Fixer.dmg (universal),
                                                        # dist/Media-Fixer-arm64.dmg and -x86_64.dmg
  ```

  More in [MacApp/Packaging/README.md](MacApp/Packaging/README.md).
</details>

---

## Credits

- Made by Bryan at South Florida Media.
- TV information from [TVmaze](https://www.tvmaze.com) (CC BY-SA). Free movie information from
  IMDb suggestions, Cinemeta and Wikidata.
- When you use your own TMDB key: this product uses the TMDB API but is not endorsed or certified
  by TMDB.
- Picture quality is checked with ffprobe and ffmpeg from the FFmpeg project. The Mac app also
  bundles Python (PSF license) and ffprobe; see [THIRD-PARTY.md](THIRD-PARTY.md).
- Plex, Jellyfin, Emby, Kodi and Infuse are trademarks of their owners; Media Fixer is not affiliated with them.

## License

[MIT License](LICENSE). Copyright (c) 2026 South Florida Media. You may use, copy, change and share
Media Fixer as long as you keep this notice. It comes with no warranty.
