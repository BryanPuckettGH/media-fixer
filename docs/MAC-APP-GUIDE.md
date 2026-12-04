# Media Fixer for Mac: user guide

For Media Fixer 2.2.0. Media Fixer used to be called Plex Fixer. It is not made by Plex, Jellyfin,
Emby, Kodi or Infuse, and is not connected to them.

**Contents**

1. [What Media Fixer does](#1-what-media-fixer-does)
2. [Installing](#2-installing)
3. [The first time you open it](#3-the-first-time-you-open-it)
4. [Your first scan, step by step](#4-your-first-scan-step-by-step)
5. [Movies and TV shows: keep them apart](#5-movies-and-tv-shows-keep-them-apart)
6. [Reading the results: movies](#6-reading-the-results-movies)
7. [Reading the results: TV shows](#7-reading-the-results-tv-shows)
8. [Fixing](#8-fixing)
9. [Add New Downloads](#9-add-new-downloads)
10. [More tools](#10-more-tools)
11. [The holding folder](#11-the-holding-folder)
12. [History & Undo](#12-history--undo)
13. [Your media server](#13-your-media-server)
14. [Settings, one by one](#14-settings-one-by-one)
15. [Updates](#15-updates)
16. [Menus and keyboard shortcuts](#16-menus-and-keyboard-shortcuts)
17. [Troubleshooting](#17-troubleshooting)
18. [Questions people ask](#18-questions-people-ask)
19. [Where Media Fixer keeps its own files](#19-where-media-fixer-keeps-its-own-files)
20. [Words used in this guide](#20-words-used-in-this-guide)

---

## 1. What Media Fixer does

Media Fixer tidies a messy movie or TV folder. It names everything the way your player likes it:
**Plex, Jellyfin, Emby, Kodi or Infuse**, or plain tidy names for any other player.

It finds:

- **Duplicates.** The same movie (or episode) more than once. Media Fixer picks the copy to keep
  and says why.
- **Junk.** Sample clips, download leftovers such as `www.YTS.MX.jpg`, and folders with no movie
  left in them.
- **Problem files.** Movies of very low quality, and files that cannot be played.
- **Messy names.** `Kung.Fu.Panda.3.2016.1080p.BluRay.x264-[YTS.MX]` becomes
  `Kung Fu Panda 3 (2016)`.

It works in two parts:

1. **It looks and shows you a plan.** A scan only reads. Nothing in your library changes.
2. **You decide to fix.** Nothing moves until you press a fix button and confirm.

Its promises:

- **Nothing is deleted by a fix.** What a fix takes out goes into a holding folder next to your
  library. You empty it yourself when you are happy.
- **Nothing is overwritten.** If a file changed since the scan, or a new name is already taken,
  that item is left alone.
- **Every fix can be undone,** from **History & Undo**.

A few buttons do remove things, and each one asks first: **Move to Trash…** (puts files in your
Mac's Trash, where you can still get them back), **Empty Trash in Plex** and **Clear Cache…**.
They are explained where they appear.

The usual order for a movie folder is:

**Scan → Remove Duplicates → Clean Up → Rename & Organize → let your media server rescan → empty
the holding folder.**

**Fix Everything** does the first three fixes in one go.

---

## 2. Installing

### What your Mac needs

- **macOS 14 (Sonoma) or newer.** Apple silicon (M1 and later) or Intel.
- **Nothing else.** Python and ffprobe (the tool that measures the real picture quality of each
  video) come inside the app. You do not need to install Python.
- **Optional: ffmpeg.** Only the [check for damaged videos](#check-for-damaged-videos) needs it.
  Everything else works without it.

There are three ways to install. Pick one.

### Way 1: one line in Terminal (easiest)

1. Open **Terminal** (in **Applications → Utilities**).
2. Paste this line and press Return:

   ```sh
   curl -fsSL https://southflmedia.com/mediafixer/install.sh | bash
   ```

It downloads the newest Media Fixer for your Mac's chip, checks it against the checksum GitHub
publishes, puts it in your **Applications** folder and opens it. If you already have an older
copy, quit Media Fixer first: the new copy is put in place and the old one then goes to the
Trash. If something goes wrong, the old copy is put back.

### Way 2: Homebrew

If you use Homebrew, type this in Terminal:

```sh
brew install --cask bryanpuckettgh/tap/media-fixer
```

### Way 3: download the disk image

Go to the [latest release](https://github.com/BryanPuckettGH/media-fixer/releases/latest) and
download the disk image (`.dmg`) for your Mac:

| Your Mac | File |
| --- | --- |
| Apple silicon (M1 and later) | `Media-Fixer-arm64.dmg` (smallest) |
| Intel | `Media-Fixer-x86_64.dmg` |
| Not sure | `Media-Fixer.dmg` (works on both, bigger) |

Not sure which Mac you have? Choose **Apple menu → About This Mac**. A Mac with Apple silicon
shows a **Chip** (such as Apple M2). An Intel Mac shows a **Processor**.

Then:

1. Open the disk image.
2. **Drag Media Fixer onto the Applications folder before you open it.** Do not open it straight
   from the disk image or from Downloads. macOS would then run it from a hidden temporary copy and
   may ask for the same permissions again and again.
3. Eject the disk image. You can delete the `.dmg` file.

**Updating this way?** Quit Media Fixer first, then drag the new one onto Applications and choose
**Replace**. Your settings, corrections and undo history are kept.

### Opening it the first time ("Open Anyway")

Media Fixer is not from the App Store, so macOS blocks it the first time. That is normal. You only
do this once. (If you installed with the Terminal line, it already took care of this, so you can
usually skip this part.)

**macOS 15 (Sequoia) and later:**

1. Open Media Fixer from your **Applications** folder. macOS says it was not opened.
2. Click **Done** (not **Move to Trash**).
3. Open **System Settings → Privacy & Security** and scroll down.
4. Next to the message about Media Fixer, click **Open Anyway**.
5. Click **Open Anyway** again and confirm with your password or Touch ID.

**macOS 14 (Sonoma):** right-click (or Control-click) Media Fixer in Applications, choose
**Open**, then click **Open**.

The first time Media Fixer looks at a network drive, an external drive, or your Desktop, Documents
or Downloads folder, macOS asks if it may. Click **Allow**. Media Fixer needs this to read your
library.

---

## 3. The first time you open it

### "How do you watch your movies and shows?" (Optimize for)

On the very first launch, Media Fixer asks which player you use. Click one card, then
**Continue**:

| Choice | What it means |
| --- | --- |
| **Plex** | Plex-style names and collection folders. The default. |
| **Jellyfin** | Names and folders Jellyfin matches reliably. |
| **Emby** | Names and folders Emby matches reliably. |
| **Kodi** | Names and folders Kodi's scrapers understand. |
| **Infuse** | Tidy names for Infuse on Apple TV, iPhone and iPad. |
| **Just tidy my files** | Clean, readable names that work anywhere. |

You can change this later in **Settings → General → Optimize for**. It is used the next time you
scan.

What changes between them:

- **Special cuts (editions).** Plex and Infuse put the edition in the folder name:
  `Gladiator (2000) {edition-Extended}`. The others put it at the end of the file name only:
  `Gladiator (2000) - Extended.mkv`.
- **Several editions or copies of one movie.** For Jellyfin, Emby and Kodi, every edition and copy
  of a movie shares one folder with no quality tag on the folder, for example
  `Blade Runner (1982)/Blade Runner (1982) - Final Cut [4K].mkv`.
- **ID tags in folder names** (only if you turn them on, see
  [Movie ID in folder names](#movie-id-in-folder-names)). Plex and Infuse write `{imdb-tt…}` or
  `{tmdb-…}`. Jellyfin and Emby write `[imdbid-tt…]` or `[tmdbid-…]`. Kodi and "Just tidy" never
  add one, but keep one that is already there.

### The Welcome screen

- **Drop your Movies or TV Shows folder here** (or click **Choose Folder…**).
- **Open a Previous Report…** opens an earlier scan without scanning again.
- **Back to …** returns to the results you had open, if there are any.
- **Add New Downloads…** files finished movie downloads into your library (see
  [section 9](#9-add-new-downloads)).
- On the right, **Ready to go?** ticks off what is done, and **Recent libraries** lists the folders
  you scanned before. Click one to pick it again. Right-click one for **Scan Now**,
  **Open Last Report** or **Remove from List**.

Normally there is nothing to set up. If something Media Fixer needs is missing (this is rare,
because everything comes inside the app), the Welcome screen says so and offers
**Help Me Set Up…**.

---

## 4. Your first scan, step by step

1. **Connect your drive.** Open it in Finder first, so your Mac is connected to it.
2. **Open Media Fixer.**
3. **Choose your folder.** Drop it on the window or click **Choose Folder…**. Pick the folder your
   media server's library uses: the one that holds all your movie folders (for example `Movies`).
   Do not pick a single movie's folder. Do not pick the whole drive.
4. **Check "This folder has: Movies / TV Shows".** Media Fixer guesses from the names. If the names
   look like the other kind, it shows a hint with a **Switch to …** button. See
   [section 5](#5-movies-and-tv-shows-keep-them-apart).
5. **Click Scan Movies** (or **Scan TV Shows**). You see what it is doing and how long it has
   taken.
   - The first scan of a big library on a network drive takes a few minutes. Later scans are much
     faster, because Media Fixer remembers the files it has already checked.
   - You can press **Stop** at any time. Scanning only reads, so nothing will have changed.
6. **Read the results.** See [section 6](#6-reading-the-results-movies) (movies) or
   [section 7](#7-reading-the-results-tv-shows) (TV). Nothing has changed yet. Overview says
   "Nothing has been changed yet. This is a preview."
7. **Untick anything you want left alone.**
8. **Fix.** See [section 8](#8-fixing). Every fix shows what it will do and waits for you.
9. **Let your media server rescan** the library. Media Fixer can do this for you (see
   [section 13](#13-your-media-server)).
10. **When you are happy,** empty the holding folder. See [section 11](#11-the-holding-folder).

> **Want to go gently?** Do Remove Duplicates and Clean Up first, then use your media server for a
> day or two. Do Rename & Organize when you feel sure.

---

## 5. Movies and TV shows: keep them apart

Media servers want movies and TV shows in **separate folders** and **separate libraries**. If they
are mixed, they can match things wrongly or skip files.

A good layout on your drive:

```
Media/
    Movies/                 ← your movie library points here
    TV Shows/               ← your TV library points here
    _Plex Fixer Holding/    ← made by Media Fixer; keep it out of your libraries
```

Scan one folder at a time, with the right choice (**Movies** or **TV Shows**).

If TV episodes are sitting in your movie folder, Media Fixer can move them to your TV folder for
you. See [Move TV shows out of your Movies folder](#move-tv-shows-out-of-your-movies-folder).

### How movies end up (Plex)

```
Movies/
    12 Angry Men (1957) [1080p]/
        12 Angry Men (1957) [1080p].mkv
        12 Angry Men (1957) [1080p].en.srt
        poster.jpg   fanart.jpg
    Kung Fu Panda/                                ← a collection folder
        Kung Fu Panda (2008) [1080p]/
        Kung Fu Panda 3 (2016) [4K HDR]/
    Gladiator (2000) {edition-Extended} [1080p]/
```

- Each movie gets its own folder, named `Title (Year)`. The video file has the same name.
- `[1080p]` and `[4K HDR]` show the picture quality. Media servers ignore them. You can turn them
  off.
- Subtitles sit next to the movie with a language code (`.en.srt`), so your player finds them.
- Pictures get the standard names players look for: `poster.jpg`, `fanart.jpg`, `clearlogo.png`
  and so on.

### How TV shows end up

```
TV Shows/
    Band of Brothers (2001)/
        poster.jpg   fanart.jpg
        Season 01/
            Band of Brothers (2001) - s01e01 - Currahee [1080p].mkv
            Band of Brothers (2001) - s01e01 - Currahee [1080p].en.srt
            Band of Brothers (2001) - s01e02 - Day of Days [1080p].mkv
```

- `s01e01` means season 1, episode 1.
- Specials go in `Season 00`.
- One file holding two episodes is named with both: `s01e01-e02`.
- Each show's folder must sit **directly** inside your TV folder. That is why collection folders
  are for movies only.

---

## 6. Reading the results: movies

After a scan, the results window lists its sections down the side, with a count next to each.
The top of the list shows the library's name, which player it is optimized for, and when it was
scanned. Nothing has changed yet.

You can **search** with the box at the top right: `x men`, `x-men` and `xmen` all find X-Men.

In most lists you can click a row to select it (Shift-click or Command-click for more), press
**Space** for Quick Look, press **Return** to show it in Finder, or right-click for **Show in
Finder**, **Quick Look**, **Copy Path** and **Move to Trash…**.

**Scan Another Folder** at the bottom of the sidebar goes back to the Welcome screen.

The toolbar has **Rescan**, **Clean Up**, **Rename & Organize**, **Fix Everything** and **More**
(Show Library in Finder, Show Selected in Finder, Open Full Report, Show Report Folder in Finder,
History & Undo, Settings…).

### Overview

A summary of what Media Fixer found, as cards. Click a card to open its section:

- **Space you can free in one click**: what Remove Duplicates and Clean Up would free now, and how
  much more after you check the duplicates that need a look.
- **Duplicate movies**: how many are safe to remove, and how many need a look.
- **Low quality**: very low resolution or can't be played.
- **Junk & samples**: download leftovers and sample clips.
- **Folders to tidy**: folders that get clean names.
- **Collections**: series grouped in one folder, like Harry Potter.
- **Missing artwork**: movies without a full set of pictures.
- **Need an online look-up**: movies that could not be identified for sure.
- **Space hogs**: files much bigger than others of their quality.

Below the cards are a few **Highlights** (with an **All Library Stats** button) and a
**Picture quality** chart: how many movies are 4K HDR, 4K, 1080p, 720p, SD or Unknown, and how
much space each takes. The quality is measured from each video, not taken from its name.
**Unknown** means it could not be measured. If the scan did not check the videos, the chart says
"guessed from the names".

### Duplicates

One entry for each movie you have more than once. Each copy shows its real picture quality, its
size and length, and where it is. A note in plain words says which copy is kept and why. Each entry
also says how much space it frees.

The entries come in two groups:

- **Safe to remove.** Media Fixer is sure. The extra copies are ticked and will go to the holding
  folder. **Untick a copy to keep it anyway.**
- **Needs a look.** Media Fixer was not completely sure, so these are never removed
  automatically. Compare them yourself. The note says why, for example: the copies have different
  lengths (one may be a different cut), one copy could not be read, or you have a 4K and a 1080p
  copy and **Ask me** is chosen in Settings.

The **Remove Duplicates…** button at the top moves only the ticked duplicate copies to the holding
folder.

### Rename & Organize

The new names, with the old name next to each one, grouped by collection. This is what you will
see in Finder after **Rename & Organize**.

- **Only show changes** hides movies that are already tidy.
- **Untick a movie** to keep its current names. **Select All** and **Deselect All** do this for
  every movie.
- **Expand All** and **Collapse All** open and close the collections.
- A movie that is held back says why ("Left alone: …").

The **Rename & Organize…** button at the top starts the fix.

### Collections

The collection folders Media Fixer would make, such as `Harry Potter/`, with the movies that go in
each, how many and how big. Click a collection to see its movies. These folders keep Finder tidy;
your media server builds its own collections.

### Clean-up

Everything Clean Up would move to the holding folder, in groups: junk files (download leftovers),
sample clips, folders with no movie left in them, and other leftovers. Each item shows its size.

- **Untick anything** you want to stay where it is. **Select All** and **Deselect All** do this
  for every item.
- Hidden system files such as `.DS_Store` are listed but left alone: your Mac makes them again
  anyway.
- The line at the top says how many items Clean Up will move and how much space that is.

The **Clean Up…** button at the top starts the fix. Clean Up never touches duplicates.

### Quality

At the top is the [check for damaged videos](#check-for-damaged-videos).

Below it, movies that may need a better copy: very low resolution (below your
[minimum quality](#minimum-quality)), can't be played (often an unfinished download), no picture
in the file, a very small file, or something that looks like a sample clip. Each row shows the
problem, the picture size and a suggestion.

These are your only copy, so **no fix ever moves them**. Find a better copy, or select them and
choose **Move to Trash…** (it moves the whole movie folder, or every part of the movie, to your
Mac's Trash, after asking).

### Needs Attention

Things Media Fixer was not sure about, or did not touch:

- **Move TV shows to your TV folder…**: shown only when the scan found TV episodes in your movie
  folder. See [Move TV shows out of your Movies folder](#move-tv-shows-out-of-your-movies-folder).
- **Need an online look-up**: movies it could not identify for sure. Rename & Organize leaves
  their names alone. **Turn On Online Look-up…** opens Settings; turn it on and scan again.
- **Left alone (something's in the way)**: movies Rename & Organize keeps as they are. Each one
  says what is in the way.
- **Never touched**: folders Media Fixer always leaves alone, such as hidden folders,
  tinyMediaManager's `.deletedByTMM` trash folder and Plex's own optimized versions.
- **Unfinished downloads**: folders such as `Incomplete` or `Pending Files`, and `.part` files.
  Never touched.
- **Could not be read**: folders that could not be opened during the scan.
- **Missing artwork**: movies without a full set of pictures (poster, fan art, clear logo, clear
  art, banner, disc art, landscape). **Download Missing Artwork…** fills in posters, backgrounds
  and logos. See [Download Missing Artwork](#download-missing-artwork).

### Library Stats

What is in your library: how many movies and hours, video and sound formats, HDR, movies by
decade, the **Biggest files**, **Space hogs** (files that use at least twice the usual space for
their quality, so they could be re-encoded or replaced), movies **Worth upgrading** (best copy
below 1080p) and a few **Highlights**. Right-click a file for **Reveal in Finder**.

It only reads. If the scan did not check the videos, it says the numbers come from the file names.

### History & Undo

Your past fixes for this library. See [section 12](#12-history--undo).

### The full report

Each scan also saves a full report as a web page. **Open Full Report** (at the bottom of the
sidebar, in the **More** menu, or **Library → Open Full Report**) opens it in your browser. It
works offline. It has the same findings, and each copy of a duplicate has a badge: **KEEP**,
**REMOVE** or **CHECK**.

---

## 7. Reading the results: TV shows

For a TV folder, the sections are **Overview**, **TV Shows**, **Duplicates**, **Clean-up**,
**Needs Attention**, **Missing Episodes** and **History & Undo**.

### Overview

How many shows and episodes you have, with cards for **Episodes to rename**,
**Duplicate episodes**, **Space you can free**, **Not episodes** and **Need a look**.

### TV Shows

Each show with its seasons and episodes, and their new names. Season 0 is shown as **Specials**.
**Only show changes** hides episodes that already have the right name. Untick an episode to leave
it as it is.

### Duplicates

Episodes you have more than once, with the copy to keep. Ticked copies go to the holding folder.
Untick one to keep it.

### Clean-up

Junk that would go to the holding folder, and files that are not episodes (these are left alone,
but listed so you can check them).

### Needs Attention

Episodes Media Fixer is not sure about wait here. It never does these on its own. Tick the ones
that are right (**Approve All** and **Approve None** help with long lists); the ticked ones are done
together with the other changes when you press **Fix Everything**. The rest stay as they are.

### Missing Episodes

**Check for Missing Episodes** compares your shows with TVmaze's free episode lists and lists the
episodes that have aired but are not in your library. It only runs when you press the button, and
it changes nothing in your library.

- It needs **online lookup** to be on (**Settings → Naming → Online**). If it is off, this section
  says so and offers **Open Settings…**. Only the show names (or ID numbers your files already
  have) are sent.
- The results show, per show and season, what is **missing**, what is **not aired yet**, and
  **possible misnumbering** (episodes TVmaze does not know by that number, so the file may be
  numbered differently).
- **Copy List** copies the missing episodes as text. **Check Again** checks once more.
- Specials (season 0) are left out unless you turn on **Include specials in Missing Episodes**
  in **Settings → Checking Files**.
- If the scan was made without online lookup, shows are matched by name only. Scan the TV folder
  again with online lookup on for better matches.

---

## 8. Fixing

### Before you fix

- Read the results first. Untick anything you want left alone.
- Keep the drive connected. Keep your Mac awake and plugged in during a big run.
- You do not need to stop your media server.

The fixes are on the toolbar, in the section they belong to, and in the **Library** menu. A fix
button is greyed out when there is nothing to do, when the drive is not connected, or while
something else is running. Hold the pointer over it to see why.

Every fix first shows a window with what will happen and what is left alone. Then:

- **Show Exactly What Will Happen…** runs a dry run and lists every item, where it goes and why,
  with a search box. Nothing is changed.
- **Cancel** stops there.
- The blue button (for example **Clean Up**) does it.

While a fix runs, you see each step and how far along it is. **Stop** is safe: Media Fixer stops
between two files, and everything done so far can be undone. If it does not stop after a while,
it offers **Stop Now**.

When it is done, a window says what happened (for example "Moved 42 items to the holding folder")
and lists anything left where it was. From there you can **Show in Finder**, **Show Details** (the
log), tell your media server to rescan, and **Scan Again Now** (recommended, so the results match
your library again).

If Media Fixer is in the background when a fix finishes, it shows a Mac notification.

### Remove Duplicates

Moves the ticked duplicate copies from the **Safe to remove** group to the holding folder. Nothing
else.

It never moves:

- anything under **Needs a look**;
- a copy you unticked;
- a movie you have only once, even if its quality is very low.

How it keeps your movies safe:

- Just before each move, it checks the copy is exactly as the scan saw it. Anything new or changed
  is skipped and listed.
- An extra copy moves only while the copy being kept is still there.
- If both copies share one folder, only the extra copy's video file moves.
- If the extra copy has subtitles in a language the kept copy lacks, those subtitles are first
  copied next to the kept copy, named so your player finds them. This only happens when both
  copies are about the same length, so the subtitles fit. Otherwise the extra copy stays where it
  is.
- Everything moves within the same drive, so even big movies move in an instant.

### Clean Up

Moves the ticked junk files, sample clips and leftover folders to the holding folder. It does not
touch duplicates and does not rename anything.

It never moves unfinished downloads, hidden system files such as `.DS_Store`, or anything you
unticked.

### Rename & Organize

Gives your movies clean names. Do it after Remove Duplicates and Clean Up.

If the library changed since the scan (for example because of a fix), Media Fixer first scans it
again by itself. Then it renames. Then it scans once more to check the result.

What it does:

- gives each movie its own folder named `Title (Year)`, and names the video file the same;
- adds the picture quality at the end, if that setting is on;
- marks special cuts in the way your player reads them;
- puts movies of a series into one collection folder, if that setting is on;
- moves subtitles next to the movie and gives them a language code: `Avatar (2009) [4K HDR].en.srt`;
- gives pictures their standard names: `poster.jpg`, `fanart.jpg` and so on;
- renames the `.nfo` info file to match the movie;
- moves spare copies of pictures and similar leftovers to the holding folder;
- removes old folders, but only when they are empty afterwards.

How it keeps your movies safe:

- It only renames on the same drive. Nothing is copied. Nothing is deleted.
- It never overwrites anything. A movie is renamed as a whole or not at all. If any of its files
  changed since the scan, or something already has one of its new names, the whole movie keeps
  its old names.
- Movies Media Fixer is not sure about keep their names, for example one that needs an online
  look-up, or one that still has a duplicate copy waiting for you to decide.
- Movies you unticked keep their names.
- If the drive stops answering, it stops after 20 failures in a row. Everything done so far is on
  the undo list. Reconnect the drive, scan again and run it again to finish.

### Fix Everything

For a movie folder, **Fix Everything** does it all, in these steps:

1. Clean up duplicates, junk and samples.
2. Scan again.
3. Rename and organize your movies.
4. Scan again to check the result.

If the library changed since the scan, it scans first. It uses the same safety checks as the
separate fixes, and duplicates that need a look are still left alone. If the clean-up has
problems, it stops before renaming anything. It does not download artwork. When it is done, it
says "Your library is tidy", with **See the Library**, **Show Holding Folder** and
**History & Undo**, and a list of what is still worth a look.

Use it once you trust the results. The first time, do the fixes one at a time, so you can check
each list.

### TV shows

For a TV folder, there is one fix: **Fix Everything**. It renames the episodes and moves the ticked
duplicates and junk to the holding folder in the same run, together with any "need a look" items
you approved. Then it scans again to check the result. In **History & Undo** it shows as
**TV shows clean-up**.

It is just as careful: it checks each file before moving it, never overwrites, and writes the undo
list before each move.

---

## 9. Add New Downloads

**Add New Downloads** files finished movie downloads into your movie library, with the same tidy
names a Rename & Organize would give them. It is for **movies only**.

Open it with **File → Add New Downloads…** (Shift-Command-D) or the button on the Welcome screen.

1. **Downloads**: click **Choose…** and pick the folder your finished downloads arrive in. Media
   Fixer remembers it, and shows how many new items are there.
2. **Movie library**: your Movies folder. If a movie report is open, it is filled in for you.
3. Click **Look for New Movies**. Media Fixer looks at the downloads folder. This changes nothing.
4. Read the plan. The downloads are in groups:
   - **Ready to add**: new movies. Untick any you don't want.
   - **Needs your OK**: each one says why (for example, your library already has a copy). The row
     shows your library's copy next to the download, so you can compare. Nothing here is added
     unless you tick it.
   - **Won't be added**: these stay in the downloads folder, with the reason.
   - **Not looked at** (at the bottom): things it skipped, each with the reason, for example
     unfinished downloads.
5. Each row shows where the movie will go, its quality and size. **Files** lists which files are
   added and which stay behind. If you downloaded two copies of one movie, tick one and it gets its
   own folder; tick both and they share a folder as versions.
6. Click **Add N Movies**.

How the movies get there:

- **Same drive:** each movie is moved (renamed) into your library. Nothing is copied.
- **Another drive:** each movie is copied, checked, and only then is the original moved to the
  holding folder on the downloads drive. Empty that yourself once you are happy.

When it is done, it lists what was **Added**, **Skipped** and **Not added**. **Undo** puts the
downloads back where they were, straight away. You can also undo it later in **History & Undo**
(it shows as **Added new downloads**). **Show Undo Folder** shows the run's folder.

While it is open, Scan Again and the fix buttons are off. When you close it after adding, the
report is marked out of date and your media server is told to rescan (if you set that up). Scan
the library again to see the new movies in the results.

---

## 10. More tools

### Download Missing Artwork

**Library → Download Missing Artwork…** or the button under **Missing artwork** in Needs
Attention. It adds missing posters, backgrounds and clear logos to your movie folders.

- It needs the internet. Without API keys it uses a free picture service. With a TMDB or
  fanart.tv key (Settings → Naming) it uses those too.
- It only adds new files. A picture you already have, under any name, is never replaced. Nothing is
  moved or renamed.
- Movies that Rename & Organize still has to move are left alone, so the pictures do not stay
  behind in the old folder. Rename first, then download artwork.
- It can be undone in **History & Undo** (it shows as **Artwork download**).

### Check for Damaged Videos

In the **Quality** section. **Check for Damaged Videos** plays a few seconds from the start,
middle and end of every movie to find broken or incomplete downloads. It only reads; nothing is
changed.

- It needs **ffmpeg**, which is not included. If it is missing, the section explains how to get
  it: install Homebrew from <https://brew.sh>, then type `brew install ffmpeg` in Terminal, then
  press **Check for Damaged Videos** again. Media Fixer looks for ffmpeg in `/opt/homebrew/bin`
  and `/usr/local/bin`.
- The results show **Damaged**, **Plays OK** and **Not checked**. Right-click a damaged movie for
  **Reveal in Finder** or **Re-download this one** (which only copies the movie's name, so you can
  look for a fresh copy).
- **Check Again** runs it once more.

### Move TV shows out of your Movies folder

When a movie scan finds TV episodes in your movie folder, **Needs Attention** shows a note with
**Move TV shows to your TV folder…**. Some players show TV episodes in a movie library as broken
movies.

1. Choose your TV folder. It must be on the **same drive** as your movies.
2. Click **Find TV Shows**. It lists each show folder, season folder or episode it would move, with
   its subtitles and artwork. Items marked "check" stay where they are unless you tick them.
3. Click **Move N to TV Folder**.

Movies are never touched. Nothing is copied or deleted, and nothing in the TV folder is
overwritten. **Put Them Back** undoes it straight away; it is also in **History & Undo** (as
**Moved TV shows out**). Afterwards, click **Scan TV Shows** to tidy the shows, and scan your
movies again.

### Write Info Files (.nfo)

**File → Write Info Files (.nfo)…** is for **Kodi, Jellyfin and Emby** only (Plex doesn't use
them). It works on a movie report made for one of those players.

It adds a small `.nfo` file next to each movie that has an IMDb or TMDB number, so your player
always matches the right movie (remakes and foreign titles too). Only movies that already have
their tidy names and a folder of their own get one, so run Rename & Organize first and scan
again. It only adds new files: it never
changes, renames or replaces anything, and movies that already have an `.nfo` are left alone. You
can undo it in **History & Undo** (as **Wrote info files**).

---

## 11. The holding folder

### Where it is

It is called `_Plex Fixer Holding` (the name is kept from before Media Fixer was renamed). It sits
**next to** your library folder, on the same drive. For example, if your movies are in
`Media/Movies`, the holding folder is `Media/_Plex Fixer Holding`.

### What is inside

- A note called `READ ME - Plex Fixer holding folder.txt`.
- One dated folder for each run, ending in what the run was: `cleanup` (Remove Duplicates or
  Clean Up), `tidy` (Rename & Organize), `tv`, `artwork`, `split` (TV moved out of the movie
  folder), `intake` (new downloads) or `nfo` (info files). For example
  `2026-11-26_20-15-03 cleanup`.
- Inside each run folder, things keep their old folder names, so you can find them. The run's undo
  list is in there too.

Your media server does not see the holding folder, as long as its library points at your library
folder itself and not at the folder above it.

### Emptying it when you are happy

Media Fixer never empties the holding folder on its own. When you are happy:

1. Check your media server first. Play a few movies. Wait a few days if you like.
2. Either:
   - in **History & Undo**, click **⋯** next to a finished fix and choose **Move to Trash…**
     (it asks first), or
   - in Finder, open the holding folder and drag the dated run folders you no longer need to the
     Trash. On a network drive, Finder may warn that they will be deleted right away. That is
     normal for network drives.

> **Once a run folder is gone, that run cannot be undone.** The run folder holds its undo list.

**History & Undo** tells you how much space fixes older than 30 days take up in the holding
folder.

---

## 12. History & Undo

Open it from the sidebar, the **More** menu, or **Library → History & Undo** (Command-Y). It lists
every run for this library, **newest first**: what it did (for example "Renamed 28 movies" or
"Moved 15 items to the holding folder"), the date, the kind of run and, for most runs, how much
space. The newest run that is not undone is marked **newest**. Runs already put back are marked
**undone**.

It shows every kind of run: Remove Duplicates and Clean Up (**Clean-up**), **Rename & organize**,
**TV shows clean-up**, **Artwork download**, **Moved TV shows out**, **Added new downloads** and
**Wrote info files**.

To undo a run:

1. **Undo the newest run first.** Then the one before it, and so on. Later runs build on earlier
   ones. If you pick an older one, Media Fixer warns you how many newer changes there are.
2. Click **Undo** and confirm.
3. At the end it tells you what it put back, and lists anything it could not.
4. Afterwards, scan the folder again in Media Fixer, and let your media server rescan.

What undo does:

- It puts moved things back where they were.
- It gives renamed files and folders their old names back. It makes the old folders again and
  removes the new ones once they are empty.
- It takes copied subtitles, downloaded artwork and written info files back out (into the run
  folder; they are never deleted). A subtitle copy is only taken out once the copy it came from is
  back, so a movie never loses its only subtitle in a language.

It is safe to undo the same run twice: the button then says **Undo Again**. If something is now in
the way, undo leaves that item alone.

The **⋯** button on each run has **Show in Finder** (the run's folder) and **Move to Trash…** (see
[Emptying it](#emptying-it-when-you-are-happy)). **Refresh** reloads the list.

---

## 13. Your media server

### Tell your media server to rescan

After a fix, your media server has to scan the library again to see the changes. Media Fixer can
ask it to do that for you. It is off until you turn it on.

1. Open **Settings → General → Media server** and turn on **Connect to my media server**.
2. Pick **Plex, Jellyfin, Emby or Kodi**.
3. **Address**: leave it empty when the media server runs on this Mac. Otherwise type its address,
   for example `http://192.168.1.20:32400` for Plex.
4. Paste the **Plex token**, **API key** or **Kodi password** and click **Save**. It is kept in
   your Mac's Keychain, never in a file or log. **Remove** deletes it again.
   - **Plex:** open Plex in a web browser, open any movie, click **⋯ → Get Info → View XML**. The
     address that opens ends with `X-Plex-Token=…`; paste the part after the `=` sign.
   - **Jellyfin:** Dashboard → API Keys → **+**. Name it Media Fixer.
   - **Emby:** Settings → Advanced → API Keys → New API Key. Name it Media Fixer.
   - **Kodi:** turn on Settings → Services → Control → **Allow remote control via HTTP**. Add a
     user name and password only if you set one there.
5. Click **Test Connection**.
6. Leave **Rescan automatically after each fix** on, or turn it off and use the button in the
   window that shows the result of a fix (**Tell … to rescan**).

### Empty Trash in Plex

With Plex, once a rescan has worked, **Empty Trash in Plex…** appears. Plex keeps entries for files
it can no longer find; emptying its trash removes them.

> Do this only after your movies show up in Plex again. Plex forgets items whose files it cannot
> find, together with their watch history. If a drive is unplugged or still waking up, those
> movies would be forgotten too.

Media Fixer shows this warning and asks before it does it.

### Doing it by hand (or with another player)

If you did not connect your media server:

1. **Scan the library** in your media server. In Plex: next to the library's name, open the **⋯**
   menu and choose **Scan Library Files**.
2. **Wait for the scan to finish.** A renamed movie looks removed and added again. It is matched
   again by name and year (or by its ID tag). Your watched status comes back with the match.
3. **In Plex, empty the trash** once everything shows up again: library **⋯** menu → **Manage
   Library → Empty Trash**.
4. **Check a few movies.** Do they play? Are the posters right? Do subtitles show?

Good to know:

- In Plex, turn on **Use local assets** (library **⋯** → **Manage Library → Edit… → Advanced**) so
  Plex uses the pictures and subtitles next to your movies.
- Posters you picked by hand may need picking again.
- A movie that gets an edition for the first time is a new item to your media server. Its watched
  status may not carry over.
- If your media server matched a movie wrongly, use its own **Fix Match** (or Identify). Or turn on
  [Movie ID in folder names](#movie-id-in-folder-names).
- Want Plex's collections to match your collection folders? In the movie library's **Advanced**
  settings, set **Minimum automatic collection size** to 2.

> **Tip for big changes in Plex:** under **Settings → Library**, you can turn off **Empty trash
> automatically after every scan** before you fix. Then a drive that drops out for a moment cannot
> make Plex forget your movies.

---

## 14. Settings, one by one

Open Settings from the menu bar: **Media Fixer → Settings…** (Command-comma), or **More →
Settings…** in the results window. It has five tabs: **General**, **Duplicates**, **Naming**,
**Checking Files** and **Advanced**.

Most settings change what the next scan plans. **After you change one, scan again** (Command-R).

> **Decide on names before your first Rename & Organize.** Optimize for, quality tags, ID tags and
> collection folders all change names. If you change one later, the next Rename & Organize renames
> everything again, and your media server has to match it all again.

### General

**Optimize for**: Plex, Jellyfin, Emby, Kodi, Infuse or Just tidy my files. See
[section 3](#how-do-you-watch-your-movies-and-shows-optimize-for). After a change it says
"Saved. Scan again (⌘R) to apply it to your library."

**Media server**: see [section 13](#13-your-media-server).

**Updates → Check for updates automatically**: on normally. See [section 15](#15-updates).

### Duplicates

**When a movie is there twice, keep**

- **Highest quality** (normal): the copy with the best real picture. Recommended.
- **Lowest quality that is still OK**: the lowest resolution that is still above your minimum
  quality. Saves space.
- **Smallest file**: the smallest readable file that is still above your minimum quality.

This only chooses between copies of the same movie. A movie you have only once is never removed.

**With a 4K and a 1080p copy**

- **Ask me** (normal): the 4K copy is kept, and the movie is listed under **Needs a look**, so the
  1080p copy stays where it is until you decide.
- **Keep only the 4K copy**: the 1080p copy goes to the holding folder without asking.
- **Keep both**: the two copies share one folder as separate versions, for example
  `Avatar (2009) - 4K HDR.mkv` and `Avatar (2009) - 1080p.mkv`. Phones and older TVs can then play
  the 1080p copy without converting.

Pick **Keep both** if people watch on phones, tablets, older TVs or away from home, or if your
media server runs on a small computer. Pick **Keep only the 4K copy** if every TV is 4K and you
need the space.

<a id="minimum-quality"></a>**Minimum quality**: 360p, 480p, 576p or 720p. Normally **720p**. Movies below this are listed as
very low quality in **Quality**. It also sets the lowest quality the two space-saving choices above
may keep. It never removes a movie you have only once; it only lists it. Choose 480p (DVD quality)
if you only want to see the really poor ones.

### Naming

**Movies**

- **Add the picture quality to names** (on normally): `Avatar (2009) [4K HDR]`. The tags are
  `[4K HDR]`, `[4K]`, `[1080p HDR]`, `[1080p]`, `[720p]` and `[SD]`. Off gives plain names:
  `Avatar (2009)`. Media servers ignore the tag. Leave it on to see each movie's quality in
  Finder.
- <a id="movie-id-in-folder-names"></a>**Movie ID in folder names**: **None** (normal), **IMDb** or
  **TMDB**. Adds the movie's ID number to its folder, such as
  `Batman Begins (2005) {imdb-tt0372784} [1080p]` for Plex. Your media server then matches exactly
  that number. Great when the number is right; a wrong number means a wrong match. Media Fixer only
  adds a number it knows (from the `.nfo` file, the name or the online lookup). Kodi and Just tidy
  never add one. Leave it on **None** unless your media server often matches the wrong film.
- **Group series in collection folders** (on normally): movies of a series share one folder, such
  as `Harry Potter/`, **only when a series has at least** 2 movies (you can raise the number).
  These folders are for you, in Finder; your media server builds its own collections. Turn it off
  if you prefer one long list, then scan again and run Rename & Organize again.

**TV shows**

- **Add episode titles to file names** (on normally):
  `Bluey (2018) - s01e01 - Magic Xylophone.mkv`. Off: `Bluey (2018) - s01e01.mkv`. Turn on online
  lookup too, so missing titles can be found.
- **TV show ID in folder names**: **None** or **TVDB**, like `Bluey (2018) {tvdb-353546}`
  (Jellyfin and Emby: `[tvdbid-353546]`). Kodi and Just tidy never add one.

**Online**

- **Look up movies that could not be identified** (off normally). Some movies have no `.nfo` file
  and a name that is hard to read, like `2018 Tomb Raider 1080p`. The online lookup finds these.
  TV episode titles and Missing Episodes use it too.
- **Where to look**:
  - **Automatic**: TMDB when you have a key, the free sources otherwise.
  - **Free (no account needed)**: IMDb suggestions, Cinemeta and Wikidata for movies; TVmaze for
    TV.
  - **TMDB (needs your API key)**.

What is sent: only the titles, years and ID numbers being looked up. The answers are kept on your
Mac, so later scans are faster. Recommended: on, with Automatic.

**Your API keys (optional)**: a **TMDB API key** and a **fanart.tv API key** (used for online
lookup and artwork). Click **Get a free TMDB key** or **Get a fanart.tv key**, paste the key, then
**Save Keys**. They are saved privately in `config.local.json` in Media Fixer's data folder and
never put into reports.

### Checking Files

- **Check every video file with ffprobe** (on normally). Media Fixer measures the real picture of
  every video, because a file called "1080p" may really be 720p. Off: quality is guessed from file
  names, which is less reliable. ffprobe comes inside the app, so there is normally nothing to
  choose here. **Choose…** lets you pick another copy.
- **Check 8 files at the same time**. Lower it (for example to 4) if your network drive struggles.
- **Include specials in Missing Episodes** (off normally). See
  [Missing Episodes](#missing-episodes).

### Advanced

- **Python**: which Python the engine uses, and **Check Again**. Media Fixer brings its own, so
  leave this alone unless asked to change it.
- **Data folder**: where Media Fixer keeps its files, with **Show Data Folder**, **Show Reports**
  and **Show Logs**. See [section 19](#19-where-media-fixer-keeps-its-own-files).
- **Cache → Clear Cache…**: Media Fixer remembers files it already checked, so later scans are
  faster. Clearing it is safe (it moves the cache to the Trash); the next scan checks every file
  again and takes longer.
- **Corrections → Show fixes.json**: your hand-made corrections. See
  [the FAQ](#18-questions-people-ask).

---

## 15. Updates

Media Fixer asks GitHub at most once a day whether a newer version is out. It only asks which
version is newest and sends nothing about you or your library. You can turn this off in
**Settings → General → Updates**.

To check now, choose **Media Fixer → Check for Updates…**, or click **Check for Updates** in the
About window (**Media Fixer → About Media Fixer**).

When there is a new version, a **Software Update** window shows what is new:

- **Download** saves the disk image for your Mac's chip to your **Downloads** folder, checks it
  against GitHub's checksum, and opens it. Then quit Media Fixer, drag the new Media Fixer onto
  Applications and choose **Replace**. It never replaces the app on its own.
- **Later** closes the window. **Skip This Version** stops reminding you about this version.
  **Release Page** opens the release on GitHub.

Updating never touches your library, settings or undo history. You can also update with the
[Terminal line or Homebrew](#2-installing).

---

## 16. Menus and keyboard shortcuts

**Media Fixer menu**: About Media Fixer, Check for Updates…, Settings… (⌘,).

**File menu**

| Command | Shortcut |
| --- | --- |
| Choose Library Folder… | ⌘O |
| Open a Previous Report… | ⇧⌘O |
| Add New Downloads… | ⇧⌘D |
| Start Over (back to the Welcome screen) | ⇧⌘N |
| Write Info Files (.nfo)… | |

**Library menu**

| Command | Shortcut |
| --- | --- |
| Scan Again | ⌘R |
| Remove Duplicates… | |
| Download Missing Artwork… | |
| Clean Up… | ⇧⌘K |
| Rename & Organize… | ⇧⌘T |
| Fix Everything… | ⇧⌘F |
| History & Undo | ⌘Y |
| Open Full Report | ⇧⌘B |
| Show Library in Finder | ⌥⌘F |
| Show Selected in Finder | ⇧⌘R |
| Show Data Folder in Finder | |

**View menu**: one item for each section of the results, with ⌘1, ⌘2, ⌘3 and so on.

You can also drop a library folder, or a report folder, on Media Fixer's window.

---

## 17. Troubleshooting

**macOS says Media Fixer cannot be opened, or that Apple could not check it.**
See [Opening it the first time](#opening-it-the-first-time-open-anyway).

**macOS keeps asking for the same permissions.**
Media Fixer is probably running from the disk image or from Downloads. Quit it, drag it onto
**Applications**, and open it from there.

**"The library folder can't be found right now. Is the drive connected?"**
Open the drive in Finder first. Then try again. The fix buttons stay greyed out until the drive is
back.

**Media Fixer cannot read the network drive.**
Open **System Settings → Privacy & Security → Files & Folders**. Find **Media Fixer** and turn on
**Network Volumes**.

**Many files "could not be read".**
They may be unfinished downloads. Or the drive dropped out during the scan. Scan again. If it keeps
happening, lower the number of files checked at the same time in **Settings → Checking Files**
(for example to 4).

**"The holding folder would be inside the movie folder."**
Your movie folder is the very top of a drive (for example a network share that holds nothing but
movie folders). Media Fixer will not put removed things inside your library. Make a folder on that
drive (for example `Movies`), move your movie folders into it in Finder, and point both your media
server and Media Fixer at that new folder.

**A fix button is greyed out.**
Hold the pointer over it to see why. Usually there is nothing to do ("There is nothing to do
here."), the drive is not connected, or something else is running. While **Add New Downloads** is
open, the fixes are off.

**Some items were skipped during a fix.**
They changed after the scan, or one of their new names was taken. Scan again and fix again.

**A movie was not renamed.**
Media Fixer was not sure about it. Look in **Needs Attention** and under **Needs a look** in
**Duplicates**. Turn on online lookup and scan again. Or rename its folder yourself to
`Title (Year)` and scan again.

**The 1080p copy of a 4K movie never goes.**
That is the normal setting (**Ask me**): it waits under **Needs a look**. Choose **Keep only the 4K
copy** (or **Keep both**) in **Settings → Duplicates** and scan again.

**The fix stopped part-way.**
The drive probably stopped answering. Everything done so far is on the undo list. Reconnect the
drive, scan again and fix again to finish. Or undo the run.

**"Scan again first: the library changed since this report."**
**Move to Trash…** only works on a fresh scan. Press **Rescan**, then try again.

**Missing Episodes says online lookup is off.**
Turn on **Look up movies that could not be identified** in **Settings → Naming**.

**The damaged-video check says it needs ffmpeg.**
Install Homebrew from <https://brew.sh>, then run `brew install ffmpeg` in Terminal.

**Write Info Files is greyed out, or says Plex doesn't use them.**
Info files are only for Kodi, Jellyfin and Emby. Set **Optimize for** to one of those, scan the
movie folder again, then try again.

**The media server connection test fails.**
Check the address (leave it empty if the server runs on this Mac), and paste the token or key
again. For Kodi, make sure remote control via HTTP is allowed.

**Your media server shows the removed copies again.**
Its library probably points at the folder above your library folder, so it can see the holding
folder. Point it at the library folder itself.

**Plex shows a movie twice after renaming.**
Empty the trash in Plex once its scan has finished.

**Media Fixer will not quit.**
It does not quit while it is moving files. Wait until it finishes, or press **Stop** first.

**Something else went wrong.**
The message says what happened. **Show Details** opens the log. If a scan failed, nothing was
changed.

---

## 18. Questions people ask

**Is anything deleted?**
A scan only reads. Fixes never delete files: what they take out goes into the holding folder, and
you empty that yourself. The only things fixes remove are empty folders left behind after renaming.
Files go to your Mac's Trash only when you choose **Move to Trash…** yourself, and Media Fixer asks
first.

**Will my media server lose my watched status?**
Normally not. A renamed movie looks removed and added again, is matched again by name and year, and
the watched status comes back. Two exceptions: posters you picked by hand may need picking again,
and a movie that gets an edition for the first time becomes a new item. In Plex, empty the trash
only after your movies show up again.

**Do I need to install Python or ffmpeg?**
No. Python and ffprobe come inside the app. Only the check for damaged videos needs ffmpeg.

**Do I need to stop my media server first?**
No. Just let it rescan afterwards (or let Media Fixer ask it to).

**Does Media Fixer change my video files?**
No. It only moves and renames files, and adds small files like pictures and `.nfo` files when you
ask. It never changes what is inside a video.

**What does it send over the internet?**
Nothing about your library unless you turn something on. With online lookup on, it sends the
titles, years and ID numbers it is looking up. Missing Episodes sends show names (or their ID numbers) to TVmaze. Artwork
download asks picture services by ID number. The update check only asks GitHub which version is
newest. A connected media server is only asked to rescan.

**What about Harry Potter in one folder?**
If all your Harry Potter films sit together in one folder, Rename & Organize gives each film its
own folder inside a `Harry Potter` collection folder. With collection folders off, each film's
folder goes straight into your movie folder instead. Media servers scan this fine, because every
film still has its own correctly named folder. Never put TV shows in a folder like this.

**Can I stop in the middle?**
Yes. Stopping a scan changes nothing. If you stop a fix, it stops safely between two files, and
everything done so far is on the undo list.

**Does it work on my Mac's own drive or a USB drive?**
Yes, with any folder you can open in Finder. The holding folder is always on the same drive as your
library.

**Can I run it again later?**
Yes. Scan any time, for example after new downloads. Movies that already have the right names are
left as they are. Or use [Add New Downloads](#9-add-new-downloads).

**How do I correct a movie by hand?**
For advanced users: put corrections in `fixes.json` in Media Fixer's data folder (**Settings →
Advanced → Show fixes.json**). Movies are found by the size in bytes of their video file. The
format is described in the README on GitHub and in `fixes.example.json`. Every scan uses it.

**I used Plex Fixer before. Is my history still there?**
Yes. On first launch Media Fixer moves the old Plex Fixer data folder to its new place. Your
holding folder keeps its old name, `_Plex Fixer Holding`, so all earlier runs can still be undone.

---

## 19. Where Media Fixer keeps its own files

Media Fixer keeps its reports and settings on your Mac, in:

`~/Library/Application Support/Media Fixer/`

To open it, choose **Library → Show Data Folder in Finder**, or in **Settings → Advanced** click
**Show Data Folder**.

- `reports/`: one dated folder for each scan (TV scans end in ` tv`). Inside:
  - `report.html` (`tv-report.html` for TV): the full report. It opens in any web browser and
    works offline.
  - `duplicates.csv`: the duplicates as a spreadsheet (for Numbers or Excel). Movie scans only.
  - `plan.json` (`tv-plan.json` for TV): the plan that the fixes use.
- `reports/.cache/`: the files already checked, and the online answers. **Clear Cache…** empties
  it.
- `logs/`: what each run did, for when something goes wrong.
- `fixes.json`: corrections made by hand.
- `config.local.json`: your TMDB and fanart.tv keys, if you added them. Keep this file private.

Media server tokens and keys are not here: they are in your Mac's Keychain.

None of these are in your library folder. Media Fixer never writes its reports there.

---

## 20. Words used in this guide

- **4K, 1080p, 720p, SD:** how sharp the picture is, from best to lowest. SD is DVD quality or
  lower.
- **HDR:** a picture with brighter highlights and richer colours.
- **ffprobe:** a free tool (part of ffmpeg) that measures what is really inside a video file. It
  comes inside Media Fixer.
- **ffmpeg:** the free tool the damaged-video check uses to play pieces of each video. Not
  included; install it with Homebrew.
- **.nfo file:** a small info file next to a movie, often made by tinyMediaManager or Media Fixer.
  It says which movie it is.
- **Holding folder:** `_Plex Fixer Holding`, where Media Fixer puts everything it takes out,
  instead of deleting it.
- **Run:** one fix (or added downloads, artwork, info files, TV move). Each run has its own dated
  folder and undo list.
- **Collection folder:** a folder that holds the movies of one series, like `Harry Potter/`.
- **Edition:** a different cut of a movie, like an Extended or Director's Cut.
- **Version:** the same movie in another quality, like a 4K copy and a 1080p copy.
- **Media server:** the program that shows your library on your TV: Plex, Jellyfin, Emby, Kodi or
  Infuse.
- **IMDb, TMDB, TVDB, TVmaze:** online movie and TV databases. Their ID numbers tell your media
  server exactly which movie or show a file is.
