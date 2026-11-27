# Plex Fixer: design spec (phase 1: scan, plan, preview)

> This is the original design for the first phase of Plex Fixer (scan, plan, preview).
> The app has grown since (apply and undo, TV shows, artwork, the Mac app), so some details
> below describe phase 1 only. The code and the README are the reference for current behaviour.

Plex Fixer scans a Plex movie library and produces a **report and a plan**:

- duplicate copies of the same movie, and which copy to keep (highest real resolution)
- very low-quality files (below 480p), unreadable files, sample clips and junk files
- a tidy target layout: `[Collection/]Title (Year)[ {edition-X}]/Title (Year)[ {edition-X}].ext`
  with artwork renamed to standard names, and movies from the same series grouped into one
  collection folder (`X-Men/`, `Transformers/`, `Kung Fu Panda/`)
- which movies are missing artwork, and which need an online lookup (TMDB / fanart.tv)

**Phase 1 never changes the library.** The scan is read-only. `Operation`s in the plan are a
preview of a future, separately approved "apply" step that is NOT part of phase 1. No module in
phase 1 may move, rename, delete, create or write anything under the scanned root. Outputs go to
the report folder only, which `cli` refuses to place inside the scanned root.

Language: Python 3.9+, **standard library only** (it must run on macOS and Windows with no pip
installs). External tool: `ffprobe` (from ffmpeg). No `multiprocessing`: use threads.

## Package layout

```
plexfixer/
  __init__.py              version
  models.py                all shared dataclasses: THE CONTRACT
  fsview.py                read-only FS views: RealFS, ListingFS
  names.py         name parsing, normalising, sanitising, file-name classification
  nfo.py           Kodi/tinyMediaManager .nfo parsing
  probe.py         ffprobe discovery, running, parsing, resolution tiers, cache, thread pool
  scan.py          walk the library through an FSView -> ScanResult (MovieUnits)
  identify.py      MovieUnit -> Identity (NFO ids, names, optional online lookup)
  decide.py        duplicate groups, keeper choice, quality flags
  organize.py      target layout, collections, artwork names, Operations (preview only)
  online.py        TMDB + fanart.tv clients (urllib), matching, artwork URL selection; mocked tests
  report.py        report.html (self-contained), plan.json, duplicates.csv
  cli.py           command line, orchestration, safety checks, progress
  __main__.py      `python3 -m plexfixer ...` -> cli.main()
tests/
  test_<module>.py       unittest only (no pytest); `python3 -m unittest discover -s tests`
  fixtures/ffprobe/*.json  sample ffprobe output (+ .err files with the stderr)
  fixtures/nfo/*.nfo       sample tinyMediaManager NFOs
  fixtures/private/        optional private listing (git-ignored); tests skip without it
```

Path conventions: every path in models is relative to the library root, uses `/`, no leading
slash, `""` = root. Use `fsview.join_rel()`. Only `fsview.RealFS`, `probe` (absolute paths for
ffprobe) and `cli` deal with absolute OS paths.

## Library patterns the code must handle

- Many movie folders have a tinyMediaManager `.nfo` with IMDb (`<uniqueid type="imdb">`,
  `<id>tt…</id>`) and TMDB ids (`<tmdbid>`, `<uniqueid type="tmdb">`), `<set><name>…
  Collection</name>`, `<runtime>` minutes. **Actors also have `<tmdbid>` tags nested inside
  `<actor>`; only direct children of `<movie>` count.**
- Folder names come in many styles: `Title (2016) 1080p`, `Title (1957) [2160p] [4K] [BluRay] [5.1]
  [YTS.MX]`, `Title 2015 1080p BluRay x264 DTS-GRP`, `The.Long.Movie.Title.2.2008.BluRay.720P.AC3.x264-GRP`,
  `2018 Tomb Raider 1080p`, `Pixels 1080p`, `Fast and Furious 7 1080p`, `X Men 2 (2003) 1080p`,
  `Alien DC (1979) [1080p]`, `Deadpool 2 Super Duper Cut (2018) 1080p`, `Top Gun - Maverick - IMAX
  (2022) 2160p`, `Title (2014) [THEATRICAL] [2160p] …`, `Title (2013) NTSC DVDR R1 Eng Spa Fr NL
  Subs`, `Some Trilogy 1-3` (several movies in one folder).
- Titles that are numbers: `1917 (2019)`, `2012 (2009)`, `2001 - A Space Odyssey (1968)`,
  `21 (2008)`, `10 Things I Hate About You (1999)`.
- Collection folders may already exist, and their names may end in a space (`Star Wars /`).
- Special folders: `.deletedByTMM/` (tinyMediaManager's trash: skip, report its size),
  `Pending Files/` (unfinished `.part` downloads: skip entirely, report, never plan anything).
- Per-folder TMM artwork: `<Video stem>-poster.jpg`, `-fanart.jpg`, `-banner.jpg`,
  `-clearart.png`, `-clearlogo.png`, `-discart.png`, `-keyart.jpg`, `-landscape.jpg`, plus
  `movieset-poster.jpg` / `movieset-fanart.jpg`. Release junk: `www.YTS.MX.jpg`,
  `YTSProxies.com.txt`, `YTSYifyUP... (TOR).txt`, `.DS_Store`.
- ffprobe is usually fast, even on a network share (well under a second per file). Typical
  widths/heights: 3840x1600 (4K scope), 1280x544 (720p scope), 704x384 and 672x288 (SD). A `.part`
  file fails with "Invalid data found when processing input". Cover art inside mkv/mp4 shows up as
  a video stream with `disposition.attached_pic == 1`: ignore those streams.
- HDR tags in ffprobe output are often unreliable: HDR is informational only and never decides
  which copy to keep.

## Module contracts

### names.py
- `parse_name(name: str, is_file: bool = False) -> ParsedName`
  - files: strip a known extension first (video/subtitle/nfo/image exts from models).
  - scene style (`The.Movie.Name.2010.1080p.BluRay.x264-GRP`): dots/underscores become spaces
    when the name has several dots and few spaces; keep dots inside known tags (`YTS.MX`, `5.1`,
    `H.264`, `DD5.1`) and initialisms like `R.I.P.D.`, `S.W.A.T.`.
  - year: prefer `(YYYY)` / `[YYYY]` (1900 ≤ YYYY ≤ next year). Otherwise the LAST bare year
    token that is not the first token. A year-like FIRST token is part of the title
    (`2012`, `1917`, `2018 Tomb Raider` → title "2018 Tomb Raider", year None, confidence low).
  - title = text before the year (or before the first release tag when there is no year),
    with release tags, brackets and trailing separators removed. `X-Men - Apocalypse` keeps its
    dash; `Top Gun - Maverick - IMAX` → title "Top Gun - Maverick", edition "IMAX".
  - edition: detect and remove from the title: Director's Cut / Directors Cut / DC (DC only as a
    standalone token immediately before the year or a release tag, e.g. `Alien DC (1979)`),
    Extended (Cut/Edition), Unrated, Uncut, IMAX, Super Duper Cut, Ultimate (Cut/Edition),
    Special Edition, Final Cut, Redux, Black and Chrome, Criterion. `Theatrical` is removed from
    the title but edition stays None (theatrical = the normal version). Plex form
    `{edition-Whatever}` is read as edition "Whatever".
  - quality: resolution from the name (2160p/4K/UHD → "2160p"; 1080p; 720p/720P; 576p; 480p; 360p;
    240p; 140p/144p → "144p").
  - part: `cd1`, `cd 2`, `part1`, `part 2`, `pt1`, `disc1`, `disk 2` at the end of the title → int.
    Not `Part 1` when it is part of a real title like `Deathly Hallows Part 1 (2010)` (that comes
    before the year).
  - confidence: "high" title + parenthesised year; "medium" title + bare year; "low" otherwise.
- `norm_title(title: str) -> str`: casefold, strip accents (NFKD), `&`→`and`, drop apostrophes,
  other punctuation → space, roman numerals ii..x as whole words → digits (`poison ivy ii` → `poison
  ivy 2`), collapse spaces. `X-Men`, `X Men`, `xmen` must all normalise to the same key: also join a
  single letter followed by a word when the pair appears with a dash in the source (simplest: map
  `x men` → `xmen` and `x-men` → `xmen`, generally `^([a-z]) ` + word joined when the original had
  `X-` or `X `). Document what you chose.
- `display_title(title: str) -> str`: nice casing for all-lower or all-upper scene titles,
  otherwise leave the casing alone.
- `sanitize_component(name: str) -> str`: Windows/SMB-safe single path component: `": "` → `" - "`,
  other `:` → `-`, `/` and `\` → `-`, `"` → `'`, drop `?*<>|` and control chars, collapse spaces,
  strip trailing spaces and dots, max 150 chars, reserved Windows names (CON, PRN, AUX, NUL,
  COM1-9, LPT1-9, case-insensitive, also with an extension) get a `_` suffix. Never returns "".
- `title_similarity(a_norm: str, b_norm: str) -> float` in 0..1 (difflib + token overlap).
- `classify_file(name: str, size: int, in_extras_dir: Optional[str] = None) -> (kind, extra_type)`:
  uses models ext sets. Sample: name has the token "sample" (`-sample.`, `.sample.`, ` sample`,
  `sample.avi`) or lives in a `Sample(s)` dir. Extras: in dirs Extras, Featurettes, Behind The
  Scenes, Deleted Scenes, Interviews, Scenes, Shorts, Trailers, Other, Specials; or suffix `-trailer`,
  `-featurette`, `-behindthescenes`, `-deleted`, `-interview`, `-scene`, `-short`, `-other`. Partial:
  `PARTIAL_EXTS` incl. double extensions like `.mp4.part`. Junk: `www.YTS.*`, `YTSProxies.com.txt`,
  `YTSYifyUP*`, `*(TOR).txt`, `RARBG*.txt`, `RARBG_DO_NOT_MIRROR.exe`, `*.url`, `*.website`, `*.lnk`,
  `Torrent downloaded from*`, `*.exe`. System: `.DS_Store`, `Thumbs.db`, `desktop.ini`, `._*`,
  `.localized`, `Icon\r`. `.txt` files that are not junk → OTHER.
- `art_type(name: str) -> Optional[str]`: `poster/folder/cover/default/movie` and `*-poster` →
  "poster"; `fanart/background/backdrop/art` and `*-fanart` → "fanart"; banner; clearart; clearlogo
  and logo; discart / disc / cdart; landscape; keyart; thumb; `movieset-poster`, `movieset-fanart`.
  Unknown image → None.
- `subtitle_info(name: str) -> (lang: Optional[str], flags: List[str])`: `Movie.en.srt`,
  `Movie.eng.forced.srt`, `Movie.English.srt`, `Movie.en.sdh.srt`.

### nfo.py
- `parse_nfo(data: bytes, relpath: str) -> NfoInfo`: tolerate BOM, odd encodings, malformed XML
  (fall back to regexes), and "URL only" NFOs (`https://www.imdb.com/title/tt0123456/`). Read only
  direct children of the root `<movie>`. ids: `<uniqueid type="imdb|tmdb|tmdbSet">`, `<imdbid>`,
  `<id>` when it looks like `tt\d+`, direct-child `<tmdbid>`. `<set><name>` (or `<set>` text in old
  format), `<edition>`, `<runtime>` (minutes), `<year>` else year from `<premiered>`. Never raises.

### probe.py
- `find_ffprobe(explicit: Optional[str] = None) -> Optional[str]`: explicit path, env
  `PLEXFIXER_FFPROBE`, `shutil.which("ffprobe")`, then common locations (`/opt/homebrew/bin`,
  `/usr/local/bin`, `C:\ffmpeg\bin\ffprobe.exe`, `%LOCALAPPDATA%\Microsoft\WinGet\Links`,
  `%ProgramFiles%\ffmpeg\bin`).
- `compute_tier(width: int, height: int) -> (int, str)`: effective = max(height,
  round(width * 9 / 16)); ≥1800 → (2160,"4K"); ≥900 → (1080,"1080p"); ≥650 → (720,"720p"); ≥540
  → (576,"576p"); ≥380 → (480,"480p"); ≥300 → (360,"360p"); ≥200 → (240,"240p"); >0 → (144,"144p");
  0 → (0,"unknown"). Checks: 3840x1600→4K, 1920x800→1080p, 1280x544→720p, 704x384→480p,
  672x288→360p, 720x576→576p, 320x240→240p.
- `parse_ffprobe_json(data: dict, file_size: Optional[int] = None) -> ProbeInfo`: pure function.
  First video stream that is not an attached picture (and codec not mjpeg/png/bmp). ok=False with
  error "no video stream" if none. bit_rate: format bit_rate, else size*8/duration. hdr: DOVI
  side data → "DV"; color_transfer smpte2084 → "HDR10" ("HDR10+" with SMPTE2094-40 side data);
  arib-std-b67 → "HLG". bit_depth from bits_per_raw_sample or pix_fmt (`10le` → 10). Max audio
  channels and that stream's codec.
- `probe_file(abs_path: str, ffprobe: str, timeout_s: float = 60, file_size=None) -> ProbeInfo`:
  `subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format",
  "-show_streams", abs_path], stdin=DEVNULL, capture_output=True, timeout=…)`; on Windows pass
  `creationflags=subprocess.CREATE_NO_WINDOW`. Timeout/OSError/bad JSON → ok=False with a short
  error. Never raises.
- `class ProbeCache(path: Optional[str])`: JSON file, key `f"{abs_path}|{size}|{int(mtime)}"`,
  `get(key) -> Optional[ProbeInfo]`, `put(key, info)`, `save()` (atomic: temp file in the same
  dir + `os.replace`). The cache lives in the report/cache folder, never in the library.
- `probe_many(jobs: List[Tuple[str, int, float]], ffprobe: str, workers=8, timeout_s=60,
  cache: Optional[ProbeCache]=None, progress: Optional[Callable[[int, int], None]]=None) ->
  Dict[str, ProbeInfo]`: jobs are `(abs_path, size, mtime)`; result keyed by abs_path.
  ThreadPoolExecutor; Ctrl-C cancels pending work (`shutdown(cancel_futures=True)`) and re-raises;
  saves the cache every 100 results and at the end.

### scan.py
- `scan_library(fs, settings: Settings, progress: Optional[Callable[[str], None]] = None) ->
  ScanResult`. Reads ONLY through `fs.listdir()` / `fs.read_bytes()` (for `.nfo` files, ≤2 MB).
  - Walk from root. Directories matching `settings.skip_dir_patterns` (by name) are not
    descended into: record `SkippedDir` with a reason ("tinyMediaManager trash" for `.deletedByTMM`,
    "download folder" for pending/incomplete, "hidden folder", "Plex Fixer holding folder") and the
    total size/count of files under it (walk it for sizes only).
  - A directory with `VIDEO_TS`/`BDMV` subfolder, or `.vob`/`.iso` files → one unit with
    `disc_structure=True`.
  - A "movie folder" is a directory that directly contains main videos (kind VIDEO after
    `names.classify_file`; samples, extras and partials don't count). Files in its extras/sample
    subfolders belong to it. Subtitles in a `Subs/` subfolder belong to it.
  - Several main videos in one folder:
    - names that differ only by part markers (cd1/cd2/part1/part2/pt1) → ONE unit, videos ordered
      by part;
    - otherwise → one unit per video, `shared_folder=True`, each identified by its file name.
      Assign artwork/NFO/subtitles to the unit whose video stem they start with; files that match
      no stem stay with the first unit only when the folder is NOT shared, else go to `other` of
      the unit with the closest name (document the rule).
  - `container_relpath`: when a movie folder's parent is not the root (e.g. `Star Wars `),
    record the parent relpath.
  - Loose videos directly in the root → a unit with `folder_relpath = ""`.
  - Folders with only `.part` files (or files of `PARTIAL_EXTS`) → `partial_downloads`, no unit.
    Partial files inside a movie folder also go to `partial_downloads` (the unit is still made
    from the complete video if there is one).
  - Empty directories → `empty_dirs`. Files that belong to no unit (at the root or in a
    collection folder) → `loose_files`. Unreadable dirs → `errors` (keep going).
  - For each unit: `parsed_folder` (folder name, when the folder is not shared and not the root),
    `parsed_file` (main video name), `nfo` = parsed NFO whose stem matches the video stem, else the
    folder's only NFO / `movie.nfo` when not shared.
  - Unit id = relpath of `videos[0]`. Units sorted by id. `total_files`/`total_bytes` cover
    everything seen, including skipped dirs.
  - `probe` stays None: cli probes afterwards and fills `unit.probe`.

### identify.py
- `clean_collection_name(name: str) -> str`: strip a trailing " Collection" / " - Collection" /
  " Saga"? (only " Collection" by default; keep "Saga" unless it is "- Saga"), trim spaces.
  "Kung Fu Panda Collection" → "Kung Fu Panda", "Star Wars " → "Star Wars".
- `identify_units(units: List[MovieUnit], online=None) -> Dict[str, Identity]`
  - NFO with imdb id → key `imdb:<id>`; else tmdb id → `tmdb:<id>`; source "nfo", confidence
    "high". Title/year from the NFO. Collection from the NFO set name (cleaned).
  - **Sanity check NFO against the name**: if the NFO title (normalised) is not similar to the
    folder/file title (similarity < 0.5) AND the years differ by > 1, add note "nfo may be for a
    different movie" and lower confidence to "medium".
  - **Runtime check**: NFO runtime vs probe duration differ by > max(10 min, 10%) → note
    "runtime does not match nfo", confidence "medium".
  - No NFO ids: key `name:<norm_title>|<year>` from the folder name, falling back to the file name
    when the folder name has no year or the folder is shared/root. No year anywhere → key
    `unit:<unit id>` (never merges) and confidence "low".
  - Edition: NFO `<edition>`, else from folder name, else from file name.
  - Collection fallback: the cleaned `container_relpath` base name (e.g. "Star Wars").
  - When `online` is given (an `online.Lookup`), units with confidence "low" or no ids get
    `online.identify(parsed, duration_s)`; a confident match → ids + "online" source. Also fill a
    missing collection from TMDB `belongs_to_collection`. Phase 1 normally runs without `online`.
- `needs_lookup(units, identities) -> List[str]`: unit ids with no NFO ids and confidence "low",
  or note "nfo may be for a different movie".

### decide.py
- `decide(units: List[MovieUnit], identities: Dict[str, Identity], settings: Settings) ->
  Tuple[List[DuplicateGroup], List[QualityFlag]]`
  - Strong groups: units sharing an identity key. A name-only unit joins an NFO-identified group
    when its `name:` key equals the group's normalised title+year AND exactly one such group
    exists; if two NFO groups with different ids share a name key, never merge them (note it).
  - Within a strong group, split by normalised edition: different editions are NOT duplicates
    (keep both; informational note).
  - Keeper choice (deterministic): readable (probe ok) first; then higher tier; then bit_rate
    (higher wins when it is more than `bitrate_tie_pct` higher; otherwise a tie, flag "tie"); tie
    → more complete folder (NFO + more artwork + subtitles), then bigger file, then shortest
    relpath, then alphabetical. Unknown tier (no probe) counts as tier from the name
    (`parsed_*.quality`) but makes the group status "review" (flag "not_probed").
  - Removal reasons in plain English: "720p copy; a 1080p copy is kept", "same 1080p quality but
    lower bitrate (4.1 vs 9.8 Mb/s)", "unreadable file".
  - Status "review" when: any duration differs from the keeper's by more than
    `max(duration_tolerance_s, duration_tolerance_pct * keeper_duration)` (flag
    "duration_mismatch"), identity confidence below "high" for any member, any member unreadable
    (flag "unreadable_member"), not probed, or a keeper-vs-other tie that was broken only by
    file size or path. Otherwise "auto".
  - 4K rule: when the keeper is tier 2160 and a member is tier 1080: flag "4k_and_1080p". If
    `settings.keep_1080p_with_4k`: keep the best 1080p copy too (action "keep", reason "kept as
    the 1080p version next to the 4K copy"). Otherwise remove it but the group status is "review"
    (the user has not decided on the 4K question yet).
  - Possible duplicates (`kind="possible"`, status "review", nothing is removed by default:
    actions "review"): units in DIFFERENT strong groups where both lack NFO ids or one lacks
    them, years equal or ±1, `title_similarity ≥ 0.85`, and durations within tolerance.
    E.g. `Iron Man 1 (2008)` vs `Iron Man (2008)`. Never pair two units whose NFO ids differ.
  - `reclaim_bytes` = sum of `all_bytes` of members with action "remove".
  - Quality flags (per unit, readable or not): probe ok but tier < `settings.min_tier` →
    "very_low_resolution" (suggested "remove" when a better copy of the same identity exists,
    else "replace"); probe failed → "unreadable" (review); no video stream → "no_video_stream";
    `video_bytes < tiny_video_bytes` and duration < 20 min → "suspected_sample".
  - group_id = `identity.key + "|" + (edition or "")`, plus `|possible|<a>|<b>` for possibles.

### organize.py
- `plan_layout(scan: ScanResult, identities: Dict[str, Identity], groups: List[DuplicateGroup],
  flags: List[QualityFlag], settings: Settings) -> Tuple[List[LayoutItem], List[Operation],
  Dict[str, List[str]]]`
  - Kept units = all units minus those with action "remove" in any group (review removals are
    still treated as removed for the layout preview, with the Operation status "review").
  - Target folder name: `sanitize_component(f"{title} ({year})")` + `" {edition-<Edition>}"`
    when there is an edition. Title from the identity (NFO title wins over the folder name).
    No year → keep the current folder name (cleaned of release tags), note "year unknown".
  - Collections: group kept units by identity.collection (case-insensitive); only collections with
    ≥ `settings.collection_min_movies` kept units get a folder `sanitize_component(collection)`.
    Movies in such a collection go to `<Collection>/<Movie folder>/`; others to `<Movie folder>/`
    at the root. Returned dict: collection name → unit ids.
  - Video file name: `<Movie folder name>.<ext>`; multi-part: `<name> - pt1.<ext>`, `- pt2`; two
    kept copies of the same movie+edition (the 1080p-with-4K rule) share one folder and get
    ` - 2160p` / ` - 1080p` suffixes (Plex versions).
  - Companion files move with the movie and are renamed: NFO → `<name>.nfo`; subtitles →
    `<name>.<lang>[.forced|.sdh].<ext>` (keep unknown-language subs' original suffix after the
    stem; keep `.idx`/`.sub` pairs together); artwork → `models.ART_BASENAMES[type] + ext` (if two
    files map to the same art name keep the larger and send the other to holding); extras keep
    their subfolder and names; `other` files keep their names.
  - `movieset-poster`/`movieset-fanart`: when the movie goes into a collection folder, ONE copy
    becomes `<Collection>/poster.<ext>` / `fanart.<ext>` and the rest go to holding (category
    "cleanup", reason "duplicate collection artwork"); otherwise they stay with the movie.
  - Removals → `to_holding` ops (dst = same relpath inside the holding folder): duplicate copies
    (whole folder when the folder holds only that unit, else just that unit's files; category
    "duplicate", status from the group), samples ("sample", auto), junk and system files ("junk",
    auto), very-low-quality units only when a better copy exists ("quality", review).
  - Moves: `mkdir` for each new folder (collection folders first), `move` for each file whose
    relpath changes, then `rmdir_if_empty` for each old folder that will be empty. Never emit a
    move whose destination is an existing file of a different unit; on any collision, append
    ` (2)` to the folder name and add a LayoutItem note. Case-only renames are moves too (note it,
    because macOS/Windows file systems are case-insensitive).
  - Disc-structure units and units inside skipped dirs are left alone (LayoutItem with
    changed=False and a note).
  - `missing_art` = `models.WANTED_ART` types the unit does not have.
  - Output must be deterministic (sorted).

### online.py (built and tested with mocked HTTP; NOT used by default in phase 1)
- Keys come from `config.local.json` in the project folder (`{"tmdb_api_key": "...",
  "tmdb_read_token": "...", "fanart_api_key": "..."}`) or env vars `PLEXFIXER_TMDB_KEY`,
  `PLEXFIXER_TMDB_TOKEN`, `PLEXFIXER_FANART_KEY`. `load_config(project_dir) -> dict`.
- `class TmdbClient(api_key=None, read_token=None, http_get=None, cache_dir=None, min_interval=0.05)`:
  `search_movie(title, year=None) -> List[dict]`, `movie(tmdb_id) -> dict`
  (`append_to_response=external_ids,images`, `include_image_language=en,null`),
  `find_imdb(imdb_id) -> Optional[int]`, `collection(collection_id) -> dict`. v3 key as `api_key`
  query param or v4 token as `Authorization: Bearer`. `http_get(url, headers) -> (status, bytes)`
  is injectable for tests; the default uses urllib with a 20 s timeout, retries 429 with backoff
  (max 3), and caches JSON responses on disk when cache_dir is set.
- `class FanartClient(api_key, http_get=None, cache_dir=None)`: `movie_art(tmdb_id) -> dict` from
  `https://webservice.fanart.tv/v3/movies/{tmdb_id}?api_key=…`; keys `hdmovielogo`,
  `hdmovieclearart`, `moviedisc`, `moviebanner`, `moviethumb`, `movieposter`, `moviebackground`
  (each a list of `{id, url, lang, likes}`). 404 → {}.
- `best_match(parsed: ParsedName, results: List[dict], duration_s: Optional[float] = None) ->
  Tuple[Optional[int], str]`: score title similarity + year (exact > ±1 > other) + popularity;
  return (tmdb_id, confidence) with confidence "high" only for a clear winner.
- `choose_artwork(tmdb_movie: dict, fanart: dict, lang="en") -> Dict[str, str]`: art type → URL.
  poster/fanart/keyart(textless poster: iso_639_1 null) from TMDB images (fallback fanart.tv);
  clearlogo/clearart/discart/banner/landscape from fanart.tv (`hdmovielogo`, `hdmovieclearart`,
  `moviedisc`, `moviebanner`, `moviethumb`); pick `lang` first then `en`, then most likes.
  TMDB images are `https://image.tmdb.org/t/p/original{file_path}`.
- `class Lookup(tmdb, fanart=None)` with `identify(parsed, duration_s=None) -> Optional[dict]`
  returning `{"tmdb_id", "imdb_id", "title", "year", "collection", "collection_id",
  "confidence"}`. No downloads in phase 1.

### report.py
- `write_report(plan: Plan, out_dir: str) -> Dict[str, str]` writes `report.html`, `plan.json`
  (`models.to_jsonable(plan)`), `duplicates.csv`, returns their paths. Writes ONLY in `out_dir`.
- `report.html`: one self-contained file (inline CSS/JS, no network), readable by a
  non-technical person, light and dark mode, works at phone width. Sections, in order:
  1. Summary cards: space that can be freed (auto vs needs-a-look), duplicate movies, very low
     quality, junk/sample files, folders to rename, collections to create, movies missing artwork,
     movies that need an online lookup. A clear line: "Nothing has been changed. This is a preview."
  2. Duplicates: one card per group: title (year) [edition], each copy with real resolution
     (tier label + WxH), size, bitrate, codec, duration, path, and KEEP / REMOVE / CHECK badge with
     the plain-English reason. Auto groups and "needs a look" groups separately; the 4K+1080p
     groups get their own explanation ("Plex can shrink 4K for phones, but it is heavy work for the
     server...").
  3. Possible duplicates (fuzzy).
  4. Very low quality / unreadable files.
  5. New folder layout: before → after, grouped by collection, collapsible; show the tree the
     user would see in Finder/Explorer.
  6. Junk and sample files.
  7. Needs an online lookup / missing artwork.
  8. Left alone: unfinished downloads, tinyMediaManager trash (with size), skipped folders, errors.
  A search box that filters cards by title. Sizes in GB/MB, bitrates in Mb/s, durations h:mm.
- `duplicates.csv`: group, title, year, edition, action, reason, tier, width, height, size_bytes,
  bitrate, codec, duration_s, relpath, status.

### cli.py / __main__.py
- `python3 -m plexfixer scan <library_folder> [--out DIR] [--no-probe] [--workers N]
  [--keep-1080p-with-4k] [--min-quality {360,480,576,720}] [--ffprobe PATH] [--online]
  [--no-open] [--quiet]`
- Safety: library folder must exist and be a dir; resolve real paths; refuse an `--out` inside
  the library (case-insensitive comparison on macOS/Windows); refuse to run if the out dir cannot
  be created. Default out: `<project>/reports/<YYYY-MM-DD_HH-MM-SS>/`; probe cache:
  `<project>/reports/.cache/probe_cache.json`. Holding dir in the plan: `<parent of library>/_Plex
  Fixer Holding` (or `<library>/_Plex Fixer Holding` if the library has no parent). Nothing is
  created there in phase 1.
- Flow: RealFS → scan → probe (unless `--no-probe`; one progress line, updates in place) → fill
  `unit.probe` → identify (with online only when `--online` and keys exist; otherwise say keys
  are missing) → decide → organize → Plan + summary → write_report → print a short summary →
  open report.html in the browser (`webbrowser.open`) unless `--no-open`.
- Exit codes: 0 ok, 2 bad arguments/paths, 3 ffprobe missing (suggest `brew install ffmpeg` on Mac,
  `winget install Gyan.FFmpeg` on Windows; `--no-probe` still works), 130 Ctrl-C.
- Launchers: `Plex Fixer.command` (macOS: asks for the folder with `osascript -e 'choose folder'`,
  runs the scan) and `Plex Fixer.bat` (Windows: PowerShell FolderBrowserDialog, then the scan).
- `README.md`: plain-English how to install ffmpeg, run it, read the report, and the safety promise.

## Notes for contributors
- Standard library only, Python 3.9-compatible syntax.
- Threads only, never `multiprocessing`.
- Tests use `unittest` (no pytest) and the sample fixtures in `tests/fixtures/`. Tests never touch
  a real library: they write only to temporary folders (`tempfile.TemporaryDirectory`) that they
  clean up.
- Keep functions small and documented; plain-English report strings.
