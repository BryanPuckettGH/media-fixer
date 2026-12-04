# Changelog

All notable changes to Media Fixer (formerly Plex Fixer) are listed here.

## 2.2.1 — 2026-12-03

### Fixed

- English messages about a single item now read correctly (for example "1 item needs a look").
- The build script works when folder settings end in a slash.

## 2.2.0 — 2026-12-03

### Added

- **Media Fixer now speaks Spanish.** When your Mac is set to Spanish (Español), every window,
  button and message in the app is in Spanish, written in plain, everyday Latin American Spanish.
  To use it in Spanish on a Mac set to another language, open System Settings > General >
  Language & Region > Applications, add Media Fixer and choose Español.

## 2.1.1 — 2026-12-03

### Fixed

- **TV scan no longer hangs on very long show names.** When an episode name had to be shortened,
  the " (2)" number that keeps two files apart was cut off too, and the scan spun forever. Names
  are now shortened from the title and show name only, and if no free name can be found the
  episode stays where it is and is marked for a look.
- **Possible-duplicate search scales.** A library with thousands of similarly named clips
  (`IMG_0001.mov` …) took minutes and gigabytes; it now finishes quickly with the same results.
- **Undo works for every kind of run** from the holding folder's READ ME and "Undo a
  clean-up.command" (artwork, TV split, new downloads, info files, TV), not only clean-ups. A run
  that changed nothing counts as undone, so it no longer blocks undoing older runs. A clean-up
  that a later run blocks names that run. A tidy-up that was cut off half-way can still be undone.
- **Stop really stops.** Stop, Ctrl-C and a quit end every running ffprobe, for movie and TV scans
  and for Add New Downloads, instead of leaving them behind.
- **Add New Downloads undo is more careful.** Undoing a copy checks the disk (size and checksum)
  instead of trusting the record alone, never touches a different file at the new name, and
  reports a failure when something could not be put back. If the undo list cannot be written,
  the copy is put back straight away.
- **Artwork and info-file undo** no longer marks files as taken out when a later rename moved
  them; the run stays "partly put back" and can be undone after that rename is undone.
- **The undo window tells the truth.** It says everything is back only when it is, and lists what
  was not put back.
- **Move to Trash is safer.** It is refused when History has a run newer than the scan, each
  video is checked against the scan right before it moves, and in Quality only the rows on screen
  are moved.
- Add New Downloads: closing the window after an add or undo always marks the report out of date
  and tells your media server; scanning and adding wait while another job runs; Scan Again and the
  fix commands are off while the window is open.
- Quitting stops the missing-episodes check and the History refresh. Media server rescan and
  trash answers from an older job no longer overwrite newer ones. TV split and Write Info Files
  refresh History.
- Jellyfin and Emby: a folder shared by several editions keeps its `[imdbid-...]` tag on the next
  run. Kodi and plain tidy names keep an id tag that is already in a folder name.
- **Install and release.** install.sh stops before downloading when GitHub's checksum is not
  available (and says why, e.g. the API rate limit) and warns when an older copy in Applications
  needs an administrator to remove it. Each disk image's Read Me names the Macs it runs on. The
  release check fails on a crash, a launch failure or a hang, and per-chip images must contain
  every chip they promise.

## 2.1.0 — 2026-12-03

### New

- **Update check.** Media Fixer asks GitHub once a day whether a newer version is out (Settings key
  `updates.autoCheck`, on by default) and **Media Fixer > Check for Updates…** or the button in the
  About window checks now. The "Update available" window shows what is new and downloads the disk
  image for your Mac's chip to Downloads, verified against GitHub's SHA-256 checksum. It never
  replaces the app on its own. The check sends only `MediaFixer/<version>` as its user agent.
- **Per-chip downloads.** `Media-Fixer-arm64.dmg` (Apple silicon) and `Media-Fixer-x86_64.dmg`
  (Intel) next to the universal `Media-Fixer.dmg`, which stays for existing links.
- **Add New Downloads** (File menu and Welcome screen). Finished movie downloads get the same
  names a tidy-up would give them and move (or, across drives, copy) into your movie library.
  Preview first, tick what to add, undo from History & Undo.
- **Tell your media server to rescan.** Set up Plex, Jellyfin, Emby or Kodi in Settings and Media
  Fixer asks it to rescan after each fix (or press the button in the outcome window). Plex can then
  empty its trash, with a warning first.
- **Library Stats**: what is in your library, the biggest space hogs and a few highlights.
- **Check for Damaged Videos** (Quality): a read-only deep check with ffmpeg.
- **Move TV shows out of your Movies folder** (Needs Attention): TV episodes the movie scan left
  alone move to your TV folder in one undoable step.
- **TV: Missing Episodes** lists aired episodes that are not in your library (from TVmaze, only when
  you press the button). **TV: Needs Attention** lets you approve "Need a look" episodes one by one.
- **Write Info Files (.nfo)** (File menu) for Kodi, Jellyfin and Emby: new files only, never
  overwrites one, undoable.
- History & Undo shows and undoes every kind of run (TV split, new downloads, info files), and a
  finished holding run can be moved to the Trash.

### Changed

- **Smaller download.** Disk images are compressed with LZMA (ULMO) instead of zlib, and the unused
  `libpython3.12.dylib` (17 MB per chip type) is no longer bundled: the bundled Python is linked
  statically. The universal image goes from 103.8 MB to 65.8 MB; the Apple silicon image is
  31.4 MB and the Intel image 37.8 MB. The build prints each part's size and stops when the
  runtime or a disk image grows past its budget.
- **install.sh** picks the disk image for your Mac's chip (falling back to the universal one),
  checks it against GitHub's SHA-256 checksum, installs the new copy next to the old one and only
  then swaps them, and moves the old copy to the Trash (Finder, else `~/.Trash/Media Fixer <date>.app`).
  If anything fails, the old copy is put back. It no longer mentions Python or ffmpeg as
  requirements.
- README and "Read Me First": Media Fixer runs on macOS 14+ on Apple silicon **or Intel** with
  nothing else to install; `brew install ffmpeg` is only for the deep check for damaged videos.
  Drag the app to Applications before opening it.
- Numbers agree everywhere (Quality, Needs Attention, Clean-up, the Fix Everything sheet) and the
  wording is plainer. Move to Trash on a movie moves the whole movie (folder or every part), never a
  folder that holds another movie.
- Accessibility: every checkbox has a spoken name, cards and recent libraries work from the keyboard,
  and the first-run screens use plain English.
- Faster scans of very large libraries.
- **Jellyfin, Emby and Kodi: one folder per movie (one-time move).** Every edition and version of a
  movie now shares one folder with no quality tag, and each file keeps its own
  (`Blade Runner (1982)/Blade Runner (1982) - Final Cut [4K].mkv`). A library that 2.0.2 already
  tidied for these servers had one folder per edition (`Blade Runner (1982) [4K]`), so the first
  tidy-up after updating moves those files into the shared folder once. The run after that plans
  nothing. Plex and Infuse libraries are not affected.
- Kodi and plain tidy names keep an IMDb/TMDB tag that is already in a folder name, in the syntax it
  was written in (`{imdb-tt...}` or `[imdbid-tt...]`), so Write Info Files still knows the movie's id
  after a tidy-up. They still never add one.

### Fixed

- Opening Media Fixer no longer breaks its own code signature. Checking the bundled Python's
  version wrote `__pycache__` into the app, so `codesign --verify --deep --strict` failed afterwards.
  Bytecode now goes to `~/Library/Caches/Media Fixer/pycache` and the version check writes none.
  The build now launches a copy once and verifies its signature again before making the disk images.
- Saving API keys no longer wipes `config.local.json` when the file cannot be read; the file is left
  as it is and Settings says so. A new `config.local.json` is created readable only by you (0600)
  from the start.
- Scan Again rescans the library of the report on screen, never a folder picked earlier.
- Fix Everything on an out-of-date report scans first; outcomes never say "nothing changed" after
  files moved; History refreshes after every run; Stop Now ends an engine that does not answer.
- Two clean-ups started close together can no longer write into the same holding run.
- Names with ':' or '\\' (Finder's "Face/Off") can be moved, tidied and undone.
- TV undo works after the drive was mounted under a new name.
- Stable names on re-runs: initialisms like S.W.A.T., decomposed accents, lowercase downloads,
  case-only renames, `.default` subtitles and `.DS_Store` files no longer cause churn in an already
  tidy library.
- Jellyfin and Emby: a folder shared by several editions keeps its `[imdbid-...]` / `[tmdbid-...]`
  tag on the next run instead of being renamed again (after the one-time move described under
  Changed).

## Unreleased

### New

- **Media Fixer.** The product is now called Media Fixer. It names folders and files for
  **Plex, Jellyfin, Emby, Kodi and Infuse**, or plain tidy names for any other player. Choose
  **Optimize for** on first launch, or pass `--target plex|jellyfin|emby|kodi|infuse|generic` to
  `plexfixer scan` and `plexfixer.tv scan`. Plex (the default) names are unchanged.
  - ID tags: Plex and Infuse `{imdb-tt...}` / `{tmdb-N}` (TV `{tvdb-N}`); Jellyfin and Emby
    `[imdbid-tt...]` / `[tmdbid-N]` (TV `[tvdbid-N]`); Kodi and plain tidy write none.
  - Editions: Plex and Infuse `{edition-X}` in the folder name; the others put ` - X` at the end of
    the file name only, and several editions of one movie share the folder `Title (Year)`.
  - A tag already in a name is kept, in either syntax.
- Names with a `{imdb-...}` / `{tmdb-...}` tag now rank between the `.nfo` and the online lookup when
  the engine decides which identity of a movie to trust.
- Part numbers written as `DVD1` / `DVD2` are recognised when scanning, like `CD1` and `Part 1`.

### Changed

- The unfinished command-line tools `plexfixer.intake` and `plexfixer.plexserver` were taken out
  of the project until their tests passed (both are back, finished, in 2.1.0).
- Install: `brew install --cask bryanpuckettgh/tap/media-fixer`, or download `Media-Fixer.dmg`.

## 2.0.0 — 2026-11-26

### New

- **Native Mac app** (SwiftUI, macOS 14+, Apple silicon). Pick a folder, scan, read the
  results (Overview, Duplicates, Rename & Organize, Collections, Clean-up, Quality,
  Needs Attention, History & Undo) and fix with Clean Up, Rename & Organize or
  Fix Everything. The app runs the same Python engine as the command line.
- **TV shows.** Scan, rename and organize TV folders into
  `Show (Year)/Season 01/Show (Year) - s01e01 - Title [1080p].mkv`, with optional
  episode titles and TVDB ID tags (`plexfixer.tv`).
- **Free online lookup without API keys.** Movies are matched with IMDb's public
  suggestions, Cinemeta and Wikidata; TV shows with TVmaze. A TMDB key is still
  supported but no longer needed.
- **Which copy to keep** for duplicates: highest quality, lowest quality that is
  still OK, or smallest file, with a minimum quality (360/480/576/720).
- **4K and 1080p copies of the same movie:** ask me, keep both (as Plex versions in one
  folder), or keep only the 4K copy.
- **Naming options:** quality tags in names (`[4K HDR]`, `[1080p]` ...) on or off, and
  ID tags in folder names (`{imdb-tt...}` or `{tmdb-...}`).
- **Collection folders** (`Harry Potter/`, `X-Men/` ...), on or off, with a minimum
  number of movies per collection.
- **Artwork:** fetch missing posters, fanart and clear logos into movie folders. It only
  adds new files and never overwrites anything, and it can be undone.
- **JSON progress** (`--json-progress`) for scan, apply, tidy, undo and history, so other
  programs (like the Mac app) can follow along.
- **History and undo:** `history` lists earlier clean-up and tidy-up runs, and each run
  can be undone.
- **Hand corrections** in `fixes.json` (see `fixes.example.json`).

### Experimental (command line only for now)

- `plexfixer.split`: move TV episodes out of a mixed movie folder into a TV folder.
- `plexfixer.health`: deep, read-only check for damaged or cut-off videos with ffmpeg.
- `plexfixer.insights`: library numbers (quality, codecs, decades, space hogs ...).
- `plexfixer.episodes_missing`: list aired TV episodes that are missing, using TVmaze.

## 1.0.0

The original command-line tool for movie folders:

- **scan** (read-only): finds duplicates, low-quality copies, samples and junk, checks
  videos with ffprobe and writes a report.
- **apply** (clean-up): moves removed copies and junk to a holding folder. Nothing is
  deleted.
- **tidy**: gives movie folders and files their tidy Plex names.
- **undo**: puts a clean-up or tidy-up back the way it was.
