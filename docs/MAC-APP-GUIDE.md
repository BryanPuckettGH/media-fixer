# Plex Fixer for Mac: user guide

For Plex Fixer 2.0 for Mac. Plex Fixer is not made by Plex, Inc.

**Contents**

1. [What Plex Fixer does](#1-what-plex-fixer-does)
2. [Installing](#2-installing)
3. [Your first run, step by step](#3-your-first-run-step-by-step)
4. [Movies and TV shows: keep them apart](#4-movies-and-tv-shows-keep-them-apart)
5. [Reading the results](#5-reading-the-results)
6. [Settings, one by one](#6-settings-one-by-one)
7. [Fixing: Clean Up, Rename & Organize, Fix Everything](#7-fixing-clean-up-rename--organize-fix-everything)
8. [The holding folder](#8-the-holding-folder)
9. [Undo](#9-undo)
10. [After fixing: in Plex](#10-after-fixing-in-plex)
11. [Troubleshooting](#11-troubleshooting)
12. [Questions people ask](#12-questions-people-ask)
13. [Where Plex Fixer keeps its own files](#13-where-plex-fixer-keeps-its-own-files)
14. [Words used in this guide](#14-words-used-in-this-guide)

---

## 1. What Plex Fixer does

Plex Fixer tidies a messy Plex folder. It works with movies and with TV shows.

It finds:

- **Duplicates.** You have the same movie (or episode) more than once. Plex Fixer picks the copy to keep.
- **Junk.** Sample clips, download leftovers such as `www.YTS.MX.jpg`, and folders with no movie left in them.
- **Problem files.** Movies of very low quality, and files that cannot be played.
- **Messy names.** `Kung.Fu.Panda.3.2016.1080p.BluRay.x264-[YTS.MX]` becomes `Kung Fu Panda 3 (2016)`, the kind of name Plex likes best.

It works in two parts:

1. **It looks and shows you a plan.** This changes nothing. Plex Fixer only reads your folder.
2. **You decide to fix.** Nothing moves until you choose a fix and confirm it.

Three promises:

- **Nothing is deleted.** What it removes goes into a holding folder next to your movie folder. You empty that yourself when you are happy.
- **Nothing is overwritten.** If a file changed since the scan, or a new name is already taken, that item is left alone.
- **Everything can be undone.** Every fix keeps an undo list.

The usual order is:

**Scan → Clean Up → Rename & Organize → check in Plex → empty the holding folder.**

**Fix Everything** does Clean Up and Rename & Organize in one go.

---

## 2. Installing

### What you need

- A Mac with macOS 14 (Sonoma) or newer.
- **Python 3.9 or newer.** Plex Fixer does its work with a helper written in Python.
- **ffprobe.** This free tool comes with ffmpeg. Plex Fixer uses it to measure the real picture quality of every video, because file names often lie.

### Step 1: put the app in Applications

1. Open the Plex Fixer disk image (the `.dmg` file).
2. Drag **Plex Fixer** onto the **Applications** folder.
3. Eject the disk image.

### Step 2: open it the first time

Plex Fixer is not from the App Store and is not registered with Apple. So the first time, macOS may ask you to confirm.

1. Open your **Applications** folder.
2. **Right-click** (or Control-click) **Plex Fixer** and choose **Open**.
3. If you now see an **Open** button, click it. You are done.
4. If macOS only offers **Done** or **Move to Trash**, click **Done**. Then:
   - Open **System Settings → Privacy & Security**.
   - Scroll down. You will see a note that Plex Fixer was blocked.
   - Click **Open Anyway**, and confirm with your password or Touch ID.
   - Click **Open**.

You only do this once.

When it opens, Plex Fixer checks that it can find Python and ffprobe. If something is missing, it tells you what to do.

The first time Plex Fixer reads a network drive, macOS asks if it may access files on a network volume. Click **Allow**. Plex Fixer needs this to read your movie folder.

### Step 3: check for Python

1. Open **Terminal** (in **Applications → Utilities**).
2. Type this and press Return:

   ```
   python3 --version
   ```

3. What you see:
   - `Python 3.9` or higher (for example `Python 3.9.6` or `Python 3.12.4`): you are set.
   - A window offering to install "command line developer tools": click **Install**. That installs Python. Then try again.
   - Anything else: install Python from <https://www.python.org/downloads/>, or with Homebrew (see step 4): `brew install python`.

### Step 4: install ffprobe (part of ffmpeg)

1. Install **Homebrew**, a free installer for tools like this. Go to <https://brew.sh>, copy the one line shown on that page, paste it into Terminal and press Return. Follow what it says.
2. Then type this and press Return:

   ```
   brew install ffmpeg
   ```

3. Quit Plex Fixer and open it again.

Plex Fixer finds Python and ffprobe by itself in the usual places. If it cannot, you can choose them in **Settings → Checking Files**.

No ffprobe? Plex Fixer can still scan without checking each video, but it then has to guess quality from file names. Its advice is less reliable.

---

## 3. Your first run, step by step

1. **Connect your drive.** Open it in Finder first, so your Mac is connected to it.
2. **Open Plex Fixer.**
3. **Choose your folder.** Pick the same folder your Plex library uses: the one that holds all your movie folders (for example `Movies`). Do not pick a single movie's folder. Do not pick the whole drive. Plex Fixer remembers the folders you have used.
4. **Check Movies or TV Shows.** Plex Fixer guesses from the folder. Make sure it guessed right. See [section 4](#4-movies-and-tv-shows-keep-them-apart).
5. **Look at the settings.** The normal settings are fine for a first run. [Section 6](#6-settings-one-by-one) explains each one.
6. **Start the scan.** You will see what it is doing, for example "Reading your folders" and "Checking each video file".
   - The first scan of about 2,000 movies on a network drive takes a few minutes.
   - Later scans are much faster. Plex Fixer remembers the files it has already checked.
   - You can stop a scan at any time. Nothing will have changed.
7. **Read the results.** See [section 5](#5-reading-the-results). Nothing has changed yet.
8. **Clean Up.** Plex Fixer asks you to confirm. You can look at the exact list of what will move first. Then confirm.
9. **Rename & Organize.** Clean Up changed the folder, so Plex Fixer first scans it again by itself. Then it renames, and scans once more to check the result.
10. **Go to Plex** and scan your library. See [section 10](#10-after-fixing-in-plex).
11. **When you are happy,** empty the holding folder yourself. See [section 8](#8-the-holding-folder).

For a TV folder, steps 8 and 9 are one fix. See [TV shows](#tv-shows) in section 7.

> **Want to go gently?** Do the Clean Up, then use Plex for a day or two. Do Rename & Organize when you feel sure.

---

## 4. Movies and TV shows: keep them apart

Plex wants movies and TV shows in **separate folders** and **separate Plex libraries**. If they are mixed, Plex can match things wrongly or skip files.

A good layout on your drive:

```
Media/
    Movies/                 ← your Plex "Movies" library points here
    TV Shows/               ← your Plex "TV Shows" library points here
    _Plex Fixer Holding/    ← made by Plex Fixer; keep it out of Plex
```

In Plex Fixer:

- Choose **Movies** for your movies folder.
- Choose **TV Shows** for your TV folder.
- Do one at a time.

If some TV shows are sitting in your movie folder, move them into your TV folder in Finder first. Then scan each folder with the right choice.

### How movies end up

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
- `[1080p]` and `[4K HDR]` show the picture quality. Plex ignores them. You can turn them off.
- `{edition-Extended}` marks a special cut. This is Plex's own way to name editions.
- Subtitles sit next to the movie with a language code (`.en.srt`), so Plex finds them.
- Pictures get the standard names Plex and other players look for: `poster.jpg`, `fanart.jpg`, `clearlogo.png` and so on.

### How TV shows end up

This follows Plex's own TV naming:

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
- `[1080p]` is the quality tag. Plex ignores it. You can turn it off.
- Specials go in `Season 00`.
- One file holding two episodes is named with both: `s01e01-e02`.
- Shows that go by date, like a nightly talk show, use the date: `Show (Year) - 2024-03-15 - Title.mkv`.
- Each show's folder must sit **directly** inside your TV folder. Plex mixes up episodes when there is an extra folder level, such as `Star Trek/Picard/Season 01`. That is why collection folders are for movies only.

---

## 5. Reading the results

After a scan, the results window lists its sections down the side. Nothing has changed yet. You can search for a movie by name: `x men`, `x-men` and `xmen` all find X-Men.

For a movie folder, the sections are:

### Overview

A summary of what Plex Fixer found: how many movies you have, how much space they use, how much space you could free, and how many movies are **4K HDR**, **4K**, **1080p**, **720p**, **SD** or **Unknown**.

The quality is measured from each video itself, not taken from its name. **Unknown** means it could not be measured.

### Duplicates

There is one entry for each movie you have more than once. Each copy shows its real picture quality (for example `4K 3840x1600`), its size and length, and where it is. A note in plain words says which copy is kept and why.

The entries come in two kinds:

- **Clear-cut.** Plex Fixer is sure. **Clean Up** moves the extra copies to the holding folder.
- **Needs a look.** Plex Fixer is not completely sure. **Clean Up leaves these alone.** The note says why, for example:
  - "Matched by name only, not by an info file."
  - "The copies have different lengths; one may be a different cut."
  - "One copy could not be read."
  - "The copies are almost the same quality."
  - "You have a 4K and a 1080p copy."

**Possible duplicates** are listed here too. These are movies with very similar names and years that might be the same film. Nothing is marked for removal. Compare them yourself.

Changed your mind about a copy? You can mark it to keep before you fix.

### Rename & Organize

The new names, with the old name next to each one. This is the folder tree you will see in Finder after **Rename & Organize**.

You can mark a movie to keep its names as they are.

### Collections

The collection folders Plex Fixer would make, such as `Harry Potter/`, with the movies that go in each.

### Clean-up

Everything that would go to the holding folder, in groups:

- **Junk files**: download leftovers such as `www.YTS.MX.jpg` or `YTSProxies.com.txt`, and hidden system files.
- **Sample clips**: short preview clips that came with a download.
- **Folders with no movie**: folders that only hold a sample, subtitles, pictures or an info file from a copy that is gone.
- **Other clean-up**: for example spare copies of pictures. These go during Rename & Organize.
- **Low quality files**: shown for your information only (see [Quality](#quality)).

Each item shows its size. Untick anything you want to keep where it is.

An item that Clean Up will not move says why. For example:

- "Needs a look: never moved automatically."
- "Not part of the automatic clean-up."
- "Hidden system file: left alone, your Mac makes it again anyway."

### Quality

Movies that may need a better copy:

- **Very low resolution**: below your minimum quality (normally 480p, which is DVD quality).
- **Can't be played**: often an unfinished download.
- **No picture in the file**, **Very small file**, or **Looks like a sample clip**.

Clean Up never moves a movie just because its quality is low. The list is there so you can look for a better copy.

### Needs Attention

Things Plex Fixer was not sure about, or did not touch:

- **Movies it could not identify for sure.** They keep their names when you rename. Turn on **Online lookup** (see [section 6](#online-lookup)) and scan again. It may find them.
- **Movies without a full set of pictures** (poster, fan art, clear logo, clear art, banner, disc art, landscape). This is for your information. This version of Plex Fixer does not download pictures. Plex gets its own posters online anyway.
- **Folders it left alone**: unfinished downloads (for example a `Pending Files` or `Incomplete` folder, or `.part` files), tinyMediaManager's trash folder (`.deletedByTMM`), Plex's own optimized versions, hidden folders, and folders that could not be read.
- **Movies whose names are left as they are**, with the reason.

### History & Undo

Your past fixes for this folder. See [section 9](#9-undo).

### For a TV folder

The sections are **Overview**, **TV Shows**, **Duplicates**, **Clean-up** and **History & Undo**.

- **TV Shows** lists each show with its seasons and episodes, and their new names. Season 0 is shown as **Specials**.
- **Duplicates** lists episodes you have more than once, with the copy to keep.
- **Clean-up** lists the junk that would go to the holding folder.
- Files that do not look like episodes are listed too, so you can check them.

### The full report

Plex Fixer also saves a full report as a web page. It opens in any browser and works offline (see [section 13](#13-where-plex-fixer-keeps-its-own-files)). It has the same findings, with slightly different section names: Summary, Duplicate movies, Possible duplicates, Very low quality and unreadable files, New folder layout, Junk and sample files, Needs an online lookup or missing artwork, and Left alone. In the report, each copy of a duplicate has a badge: **KEEP**, **REMOVE** or **CHECK**.

---

## 6. Settings, one by one

Open Settings from the menu bar: **Plex Fixer → Settings…** (or press Command-comma).

Settings change what the next scan plans. After you change one, scan again.

| Setting | Movies | TV | Recommended |
| --- | :---: | :---: | --- |
| Which copy to keep | ✓ | ✓ | Highest quality |
| 4K and 1080p copies of the same movie | ✓ | | Depends on your screens (see below) |
| Minimum quality | ✓ | | 480 |
| Quality tags in names | ✓ | ✓ | On |
| Plex ID tags | ✓ (IMDb, TMDB) | ✓ (TVDB) | None |
| Collection folders | ✓ | | On |
| Episode titles | | ✓ | On |
| Online lookup | ✓ | ✓ | On, Automatic |
| Check each video with ffprobe | ✓ | ✓ | On |

> **Decide on names before your first Rename & Organize.** Quality tags, Plex ID tags and collection folders all change names. If you change one later, the next Rename & Organize renames everything again, and Plex has to match it all again.

### Which copy to keep

This decides which copy stays when you have the same movie (or episode) more than once.

- **Highest quality**: keeps the copy with the best real picture.
- **Lowest quality that is still OK**: keeps the lowest resolution that is still above your minimum quality. Saves space.
- **Smallest file**: keeps the smallest readable file that is still above your minimum quality. Saves the most space.

**Recommended: Highest quality.** Pick another choice only if your drive is nearly full.

This only chooses between copies of the same movie. A movie you have only once is never removed by this setting.

### 4K and 1080p copies of the same movie (movies)

This is for when you have both a 4K copy and a 1080p copy of one movie.

- **Ask me** (normal): the 4K copy is kept. The 1080p copy is marked for removal, but under "Needs a look". So Clean Up leaves it where it is until you decide.
- **Keep both**: both copies stay, together in one movie folder, as Plex "versions". Each file says its own quality, for example `Avatar (2009) - 4K HDR.mkv` and `Avatar (2009) - 1080p.mkv`. Plex shows them as one movie.
- **Keep only the 4K copy**: the 1080p copy goes to the holding folder without asking.

Why it matters: Plex can shrink 4K on the fly for phones and older TVs, but that is heavy work for the computer running Plex.

**Recommended:**

- **Keep both** if people watch on phones, tablets, older TVs or away from home, or if Plex runs on a small box.
- **Keep only the 4K copy** if every TV is 4K and you need the space.

### Minimum quality (movies)

Movies below this are listed as "very low quality". The choices are 360, 480, 576 and 720 (the "p" number of the picture).

- **Recommended: 480.** That is DVD quality.
- Choose 720 if you want to see every movie that is not HD.

This setting also sets the lowest quality that **Lowest quality that is still OK** and **Smallest file** may keep.

It never removes a movie you have only once. It only lists it.

### Quality tags in names

- **On** (normal): the picture quality goes at the end of names, like `Avatar (2009) [4K HDR]`. The tags are `[4K HDR]`, `[4K]`, `[1080p]`, `[720p]` and `[SD]`. TV episodes can also get `[1080p HDR]`. HDR means HDR10, HDR10+, HLG or Dolby Vision.
- **Off**: plain names, like `Avatar (2009)`.

Plex ignores the tag.

**Recommended: On.** You can then see the quality of each movie in Finder.

### Plex ID tags

This adds a movie's ID number to its folder name, in the form Plex understands:

- **None** (normal)
- **IMDb**: a folder like `Batman Begins (2005) {imdb-tt0372784} [1080p]`
- **TMDB**: a folder like `Batman Begins (2005) {tmdb-272} [1080p]`

Only the folder gets the number. The video file inside keeps its plain name.

For TV shows, the choice is none or **TVDB**, which adds the show's TVDB number (like `{tvdb-73244}`) to the show's folder name.

Plex then matches to exactly that number. That is great when the number is right. A wrong number means a wrong match. Plex Fixer only adds a number it knows, from the movie's `.nfo` file or from the online lookup.

**Recommended: None**, unless Plex often matches movies to the wrong film. Then choose **IMDb**.

### Collection folders (movies)

- **On** (normal): movies of a series share one folder, such as `Harry Potter/`, `X-Men/` or `Top Gun/`. A collection folder is only made when you have at least two different movies of that series. You can raise that number in Settings.
- **Off**: every movie folder sits directly in your movie folder.

Plex Fixer learns the series from the movie's `.nfo` file, from a folder that already holds several movies of a series, or from the online lookup.

These folders are for you, in Finder. Plex does not make its collections from folders. It builds its own collections from online movie data. Movies inside collection folders normally scan fine in Plex. If Plex ever has trouble with them, turn this setting off, scan again and run Rename & Organize again. The movie folders then move up into your movie folder.

**Recommended: On** if you browse your movies in Finder. **Off** if you prefer one long list.

### Episode titles (TV)

- **On** (normal): `Band of Brothers (2001) - s01e01 - Currahee [1080p].mkv`
- **Off**: `Band of Brothers (2001) - s01e01 [1080p].mkv`

Plex only needs the season and episode numbers. The titles are for people. They come from the old file names, or from the online lookup.

**Recommended: On.** Turn on **Online lookup** too, so Plex Fixer can find titles that are missing.

### Online lookup

Some movies have no `.nfo` file and a name that is hard to read, like `2018 Tomb Raider 1080p`. The online lookup finds these on the internet. It is off unless you turn it on.

Where it looks:

- **Automatic**: TMDB if you have added a TMDB key, otherwise the free lookup.
- **Free (no account needed)**: public movie databases (IMDb's search, Cinemeta and Wikidata). TV shows are looked up on TVmaze, which is also free.
- **TMDB (needs your API key)**: The Movie Database. You need your own free key.

To get a TMDB key:

1. Make a free account at <https://www.themoviedb.org/signup>.
2. In your account, go to **Settings → API** and ask for a developer key for personal use.
3. Copy the **API Key** and add it to Plex Fixer.

Plex Fixer keeps the key on your Mac, in a file called `config.local.json` in its own folder (see [section 13](#13-where-plex-fixer-keeps-its-own-files)). It is never put into reports.

What is sent: only the titles, years and ID numbers of what Plex Fixer is looking up. The answers are kept on your Mac, so later scans are faster.

**Recommended: On, with Automatic.**

### Check each video with ffprobe

- **On** (normal): Plex Fixer measures the real picture size of every video. A file called "1080p" may really be 720p.
- **Off**: quality is guessed from file names only. Less reliable.

**Recommended: On.** You need ffprobe installed (see [Installing](#step-4-install-ffprobe-part-of-ffmpeg)).

### Checking Files: Python, ffprobe and speed

**Settings → Checking Files** is where you choose where Python and ffprobe are. Leave them alone unless Plex Fixer says it cannot find them.

There is also a setting for how many files Plex Fixer checks at the same time (normally 8). Lower it (for example to 4) if your network drive struggles.

### Show the list before fixing

Plex Fixer can show you the exact list of changes before it makes them. **Keep this on.**

---

## 7. Fixing: Clean Up, Rename & Organize, Fix Everything

### Before you fix

- Read the results first.
- Keep the drive connected. Keep your Mac awake and plugged in during a big run.
- You do not need to stop Plex.

Every fix asks you to confirm first. When it is done, you get a short summary, for example "Moved 42 items (120 GB) to the holding folder".

### Clean Up

**What goes to the holding folder:**

- the extra copies from the **clear-cut** duplicates;
- junk files (download leftovers);
- sample clips;
- folders with no movie in them any more, only a sample, subtitles, pictures or an info file from a copy that is gone.

**What it never moves:**

- anything that "Needs a look", and possible duplicates;
- a movie you have only once, even if its quality is very low;
- unfinished downloads;
- hidden system files such as `.DS_Store` (your Mac makes new ones anyway);
- anything you unticked, and copies you marked to keep.

**How it goes:**

1. Choose **Clean Up**. Look at the list of what will move, with sizes. Nothing has moved yet.
2. Confirm. Each item moves into a new dated folder inside the holding folder.
3. Read the summary at the end.

**How it keeps your movies safe:**

- Just before each move, it checks the item is exactly as the scan saw it. Anything new or changed is skipped and listed.
- An extra copy moves only while the copy being kept is still there.
- If both copies share one folder, only the extra copy's video file moves.
- If the extra copy has subtitles in a language the kept copy lacks, those subtitles are first copied next to the kept copy and named so Plex finds them. This only happens when both copies are the same length, so the subtitles fit. Otherwise the extra copy stays where it is.
- Copies whose length differs from the kept copy by more than a minute are never moved automatically. They may be a different cut. You find them under "Needs a look".
- Everything is moved within the same drive, so even big movies move in an instant.

### Rename & Organize

This is for movie folders. Do it after Clean Up.

If the folder changed since the scan (for example because of a Clean Up), Plex Fixer first scans it again by itself. Then it renames. Then it scans once more to check the result.

**What it does:**

- gives each movie its own folder named `Title (Year)`, and names the video file the same;
- adds the picture quality at the end, if **Quality tags** are on;
- gives special cuts Plex's edition tag: `Gladiator (2000) {edition-Extended}`;
- puts movies of a series into one collection folder, if **Collection folders** are on;
- moves subtitles next to the movie and gives them a language code: `Avatar (2009) [4K HDR].en.srt`;
- gives pictures their standard names: `poster.jpg`, `fanart.jpg` and so on;
- renames the `.nfo` info file to match the movie;
- sends spare copies of pictures to the holding folder;
- removes old folders, but only when they are empty afterwards.

**How it keeps your movies safe:**

- It only renames on the same drive. Nothing is copied. Nothing is deleted.
- It never overwrites anything. A movie is renamed as a whole or not at all. If any of its files changed since the scan, or something already has one of its new names, the whole movie keeps its old names.
- Movies Plex Fixer is not sure about keep their names. For example: the year in the name is not the year it found, it needs an online lookup, or it still has a duplicate copy waiting for you to decide.
- Movies you marked to keep their names are left as they are.
- If the network drive stops answering, it stops after 20 failures in a row. Everything done so far is on the undo list. Reconnect the drive, scan again and run it again to finish.

### Fix Everything

**Fix Everything** does it all for a movie folder, in four steps:

1. Clean up duplicates, junk and samples.
2. Scan again.
3. Rename and organize your movies.
4. Scan again to check the result.

It uses the same safety checks. If the clean-up has problems, it stops before renaming anything. When it is done, it says "Your library is tidy".

Use it once you trust the results. The first time, do Clean Up and Rename & Organize one at a time, so you can check each list.

### TV shows

For a TV folder, there is only one fix. It renames the episodes and moves duplicates and junk to the holding folder, all in the same run. Then it scans again to check the result. In **History & Undo** it shows as **TV shows clean-up**.

It is just as careful: it checks each file before moving it, never overwrites, and writes the undo list before each move.

---

## 8. The holding folder

### Where it is

It is called `_Plex Fixer Holding`. It sits **next to** your movie folder, on the same drive. For example, if your movies are in `Media/Movies`, the holding folder is `Media/_Plex Fixer Holding`.

### What is inside

- A note called `READ ME - Plex Fixer holding folder.txt`.
- One dated folder for each run, for example:
  - `2026-11-26_20-15-03 cleanup`: from a Clean Up;
  - `2026-11-26_20-40-11 tidy`: from a Rename & Organize;
  - a folder ending in ` tv`: from fixing a TV folder.
- Inside each run folder, things keep their old folder names, so you can find them. The run's undo list is in there too.

Plex does not see the holding folder, as long as your Plex library points at your movie folder itself and not at the folder above it.

### Emptying it when you are happy

Plex Fixer never empties the holding folder for you. When you are happy:

1. Check Plex first (see [section 10](#10-after-fixing-in-plex)). Play a few movies. Wait a few days if you like.
2. In Finder, open the holding folder.
3. Drag the dated run folders you no longer need to the Trash.
   - On a network drive, Finder may warn that they will be deleted right away. That is normal for network drives.

> **Once a run folder is gone, that run cannot be undone.** The run folder holds its undo list.

Tip: a `tidy` folder is usually small (a few pictures and the undo list). It costs little to keep the newest one for a while.

---

## 9. Undo

Every Clean Up, every Rename & Organize and every TV fix can be undone, until you delete its run folder.

1. Open **History & Undo** in the results window. It lists the runs in the holding folder for your library, **newest first**: what kind of run it was (**Clean-up**, **Rename & organize** or **TV shows clean-up**), the date, how many items, how much space, and whether it has already been undone.
2. **Undo the newest run first.** Then the one before it, and so on. Later runs build on earlier ones.
3. Plex Fixer asks you to confirm. At the end it tells you what it put back, for example "Put back 42 items."
4. Afterwards, scan the folder again in Plex Fixer, and scan your library in Plex.

What undo does:

- It puts moved things back where they were.
- It gives renamed files and folders their old names back. It makes the old folders again and removes the new ones once they are empty.
- It takes copied subtitles back out of the movie folder (into the run folder; they are never deleted). It only does this once the copy they came from is back, so a movie never loses its only subtitle in a language.

It is safe to run undo on the same run twice. If something is now in the way, undo leaves that item alone.

---

## 10. After fixing: in Plex

Do this in Plex (for example in Plex Web), for each library you fixed.

1. **Scan the library.** Next to the library's name, open the **⋯** menu and choose **Scan Library Files**. Plex may notice the changes on its own, but on network drives it often does not.
2. **Wait for the scan to finish.** Plex sees a renamed movie as removed and added again. It matches it again by name and year (or by its ID tag). Your watched status comes back with the match.
3. **Empty Trash.** Old entries may show as unavailable. When everything shows up again, open the library's **⋯** menu and choose **Empty Trash** (it may be under **Manage Library**). If your Plex empties the trash after every scan, this happens by itself.
4. **Turn on "Use local assets".** Then Plex uses the pictures and subtitles that sit next to your movies. Library **⋯** menu → **Manage Library** → **Edit…** → **Advanced** → tick **Use local assets** → **Save Changes**. Do the same for your TV library.
5. **Check a few movies.** Do they play? Are the posters right? Do subtitles show?

Good to know:

- Posters you picked by hand inside Plex may need picking again.
- A movie that gets an edition tag for the first time (like `{edition-Extended}`) is a new item to Plex. Its watched status does not carry over. Editions show up in Plex only if the Plex server owner has Plex Pass.
- If Plex matched a movie wrongly, use Plex's **Fix Match**. Or turn on **Plex ID tags** in Plex Fixer.
- Want Plex's collections to match your collection folders? In the movie library's **Advanced** settings, set **Minimum automatic collection size** to 2.

> **Tip for big changes:** in Plex, under **Settings → Library**, you can turn off **Empty trash automatically after every scan** before you fix. Then a drive that drops out for a moment cannot make Plex forget your movies. Empty the trash by hand once everything is back, and turn the setting on again if you like.

---

## 11. Troubleshooting

**macOS says Plex Fixer cannot be opened, or that Apple could not check it.**
See [Installing, step 2](#step-2-open-it-the-first-time). Use right-click → **Open**, or **System Settings → Privacy & Security → Open Anyway**.

**"Plex Fixer needs Python 3.9 or newer, and it could not find it on this Mac."** (or Python is too old)
Install Python from python.org, or with Homebrew: `brew install python`. Then open Plex Fixer again. If Python is somewhere unusual, choose it in **Settings → Checking Files**.

**Plex Fixer says ffprobe is missing when you start a scan.**
In Terminal, run `brew install ffmpeg`. Then quit Plex Fixer and open it again. If ffprobe is somewhere unusual, choose it in **Settings → Checking Files**. Or scan without checking each video (the results are then less reliable).

**"The library folder can't be found right now. Is the drive connected?"** (or "The movie folder was not found.")
Open the drive in Finder first. Then choose the folder again.

**Plex Fixer cannot read the network drive.**
Open **System Settings → Privacy & Security → Files & Folders**. Find **Plex Fixer** and turn on **Network Volumes**.

**Many files "could not be read".**
They may be unfinished downloads. Or the drive dropped out during the scan. Scan again. If it keeps happening, lower the number of files checked at the same time in **Settings → Checking Files** (for example to 4).

**"The holding folder would be inside the movie folder."**
This happens when your movie folder is the very top of a drive, for example a network share that holds nothing but movie folders. Plex Fixer will not put removed things inside your movie folder. Make a folder on that drive (for example `Movies`), move your movie folders into it in Finder, and point both Plex and Plex Fixer at that new folder.

**"There is nothing to do here."**
That fix has nothing to do. For example, Rename & Organize says this when every movie already has the right name.

**Some items were skipped during a fix.**
They changed after the scan, or one of their new names was taken. Scan again and fix again.

**A movie was not renamed.**
Plex Fixer was not sure about it. Look in **Needs Attention** and in **Duplicates** ("Needs a look"). Turn on **Online lookup** and scan again. Or rename its folder yourself to `Title (Year)` and scan again.

**The 1080p copy of a 4K movie never goes.**
That is the normal setting (**Ask me**): it waits under "Needs a look". Choose **Keep only the 4K copy** (or **Keep both**) in Settings and scan again.

**The fix stopped part-way (the drive stopped answering).**
Everything done so far is on the undo list. Reconnect the drive, scan again and fix again to finish. Or undo the run.

**Plex shows the removed copies again.**
Your Plex library probably points at the folder above your movie folder, so Plex can see the holding folder. In Plex, point the library at the movie folder itself.

**Plex shows a movie twice after renaming.**
Choose **Empty Trash** in Plex once the scan has finished.

**Something else went wrong.**
The message says what happened. If a scan failed, nothing was changed.

---

## 12. Questions people ask

**Will Plex lose my watched status?**
Normally not. Plex sees a renamed movie as removed and added again. On its next scan it matches the movie again by name and year, and your watched status comes back with that match. Two exceptions:

- Posters you picked by hand in Plex may need picking again.
- A movie that gets an edition tag for the first time (like `{edition-Extended}`) is a new item to Plex. Its watched status does not carry over.

To be safe, do not use **Empty Trash** in Plex until your movies have shown up again.

**Is anything deleted?**
No files are deleted. What Plex Fixer removes goes into the holding folder, and you delete that yourself when you are happy. The only things it removes are empty folders left behind after renaming. A scan only reads; it changes nothing.

**What about Harry Potter in one folder?**
If all your Harry Potter films sit together in one `Harry Potter` folder, Rename & Organize gives each film its own folder inside a `Harry Potter` collection folder:

```
Harry Potter/
    Harry Potter and the Chamber of Secrets (2002) [1080p]/
        Harry Potter and the Chamber of Secrets (2002) [1080p].mkv
    Harry Potter and the Prisoner of Azkaban (2004) [1080p]/
        Harry Potter and the Prisoner of Azkaban (2004) [1080p].mkv
```

With **Collection folders** off, each film's folder goes straight into your movie folder instead.

Plex normally scans this fine, because every film still has its own correctly named folder. The `Harry Potter` folder does not make a Plex collection; Plex builds its own collections from online movie data. If Plex ever has trouble, turn **Collection folders** off, scan again and run Rename & Organize again. Never put TV shows in a folder like this.

**Do I need to stop Plex first?**
No. Plex Fixer does not talk to Plex. Just scan the library in Plex afterwards.

**Does Plex Fixer change my video files?**
No. It only moves and renames files. It never changes what is inside a file.

**How long does it take?**
The first scan of about 2,000 movies on a network drive takes a few minutes. Later scans are much faster. Clean Up and Rename & Organize only move files within the same drive, so nothing big is copied.

**Can I stop in the middle?**
Yes. Stopping a scan changes nothing. If you stop a fix, it stops safely between two moves, and everything done so far is on the undo list.

**What does it send over the internet?**
Nothing, unless you turn on **Online lookup**. Then it sends only the titles, years and ID numbers of what it is looking up.

**Does it work on my Mac's own drive or a USB drive?**
Yes, with any folder you can open in Finder. The holding folder is always on the same drive as your movies.

**Can I run it again later?**
Yes. Scan any time, for example after new downloads. Movies that already have the right names are left as they are.

---

## 13. Where Plex Fixer keeps its own files

Plex Fixer keeps its reports and settings on your Mac, in:

`~/Library/Application Support/Plex Fixer/`

To open it, in Finder choose **Go → Go to Folder…**, paste that line and press Return.

- `reports/`: one dated folder for each scan (TV scans end in ` tv`). Inside:
  - `report.html` (`tv-report.html` for TV): the full report. It opens in any web browser and works offline.
  - `duplicates.csv`: the duplicates as a spreadsheet (for Numbers or Excel). Movie scans only.
  - `plan.json` (`tv-plan.json` for TV): the plan that the fix steps use.
- `reports/.cache/`: the files already checked, and the online answers. Deleting it is safe; the next scan just checks everything again.
- `fixes.json`: corrections made by hand. For advanced users.
- `config.local.json`: your TMDB key, if you added one. Keep this file private.

None of these are in your movie folder. Plex Fixer never writes its reports there.

---

## 14. Words used in this guide

- **4K, 1080p, 720p, SD:** how sharp the picture is, from best to lowest. SD is DVD quality or lower.
- **HDR:** a picture with brighter highlights and richer colours.
- **Bitrate:** how much data each second of video uses. Higher usually looks better.
- **ffprobe:** a free tool (part of ffmpeg) that measures what is really inside a video file.
- **.nfo file:** a small info file next to a movie, often made by tinyMediaManager. It says which movie it is.
- **Holding folder:** `_Plex Fixer Holding`, where Plex Fixer puts everything it removes, instead of deleting it.
- **Run:** one Clean Up, Rename & Organize or TV fix. Each run has its own dated folder and undo list.
- **Collection folder:** a folder that holds the movies of one series, like `Harry Potter/`.
- **Edition:** a different cut of a movie, like an Extended or Director's Cut.
- **Version:** the same movie in another quality, like a 4K copy and a 1080p copy.
- **IMDb, TMDB, TVDB, TVmaze:** online movie and TV databases. Their ID numbers tell Plex exactly which movie or show a file is.
