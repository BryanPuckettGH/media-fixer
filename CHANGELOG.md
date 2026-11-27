# Changelog

All notable changes to Media Fixer (formerly Plex Fixer) are listed here.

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

- The unfinished command-line tools `plexfixer.intake` and `plexfixer.plexserver` are no longer
  part of the project (their tests did not pass yet).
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
