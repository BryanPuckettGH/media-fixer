# Packaging Media Fixer for Mac

`MacApp/scripts/build-app.sh` turns the SwiftUI app in `MacApp/` and the Python engine in
`plexfixer/` into **Media Fixer.app** (bundle id `com.southfloridamedia.mediafixer`, version 2.2.1),
and optionally into a disk image to share.

## Build, install, share

```sh
MacApp/scripts/build-app.sh                   # build and sign the app (staging folder)
MacApp/scripts/build-app.sh --install         # ...and copy it to /Applications
MacApp/scripts/build-app.sh --dmg             # ...and make dist/Media-Fixer*.dmg to share
MacApp/scripts/build-app.sh --install --open  # ...and start it
MacApp/scripts/build-app.sh --personal-fixes  # also bundle your own fixes.json (private builds only)
```

You can run it from any folder. It needs Xcode (for Swift 6 and the icon compiler `actool`). It
builds one app for both Apple silicon and Intel Macs, then puts it together and signs it in a
staging folder **outside** any cloud-synced folder (`$PLEXFIXER_SCRATCH/packaging/stage/`), because a cloud-synced
folder's file attributes break code signing. It prints where everything went, and every step has a time
limit.

- `--install` replaces `/Applications/Media Fixer.app` only if it really is Media Fixer (bundle id
  `com.southfloridamedia.mediafixer`, or `com.plexfixer.mac` from earlier builds) and is not
  running. The old copy is moved to `$PLEXFIXER_SCRATCH/packaging/previous/`, not deleted.
- `--dmg` makes three disk images in `dist/`: `Media-Fixer.dmg` (universal, Apple silicon and
  Intel), `Media-Fixer-arm64.dmg` (Apple silicon only) and `Media-Fixer-x86_64.dmg` (Intel only).
  `PLEXFIXER_ARCHS=arm64` makes only the arm64 one. Upload all three to each release under exactly
  these names: install.sh and the in-app update check look for `Media-Fixer-<arch>.dmg` and fall
  back to `Media-Fixer.dmg`. Each image holds the app, an Applications shortcut, `Read Me First.txt`
  (install and first-launch steps for friends) and a dark background picture with an arrow.
  Finder lays out the window, so **a Finder window opens for a few seconds**; leave it alone
  (anything dropped or pasted into it is removed again). The first time, macOS may ask whether
  the app running the script may control Finder. If Finder can't do the layout within 90 seconds,
  the script makes a plain disk image instead and says so. The finished image is mounted
  privately and checked: app signature, layout, Read Me, no stray files, no quarantine flags.
- `--personal-fixes` bundles the project's `fixes.json` (your own corrections) as the app's
  starting fixes. **Without it, no fixes file is bundled**, which is what the public download
  must be. A personal disk image is named `Media Fixer (personal).dmg` (and `-arm64`, `-x86_64`) so
  it can't be mistaken for the public one.

Optional settings (environment variables):
- `PLEXFIXER_SCRATCH` (work folder): the default is `$TMPDIR/plexfixer-build`, which macOS
  clears now and then. Set it to e.g. `~/Library/Caches/MediaFixerBuild` to keep builds.
- `PLEXFIXER_ARCHS`: the default is `"arm64 x86_64"`; use `arm64` for a quicker local build.
- `PLEXFIXER_DMG_STYLE=0`: a plain disk image, with no Finder scripting.
- `PLEXFIXER_INSTALL_DIR`: for example `~/Applications` if your account is not an administrator.
- `PLEXFIXER_BUILD_DIR`, `PLEXFIXER_PACKAGE_PATH` and `PLEXFIXER_DIST_DIR`.

## Making a release

1. Set `CFBundleShortVersionString` (and `CFBundleVersion`) in `Info.plist` and add the
   `CHANGELOG.md` entry.
2. `MacApp/scripts/build-app.sh --dmg` on an Apple silicon Mac, logged in to the desktop. It stops
   (and makes no image) when either chip type fails to build, when the app crashes or never draws
   its About window in the release check, or when a disk image does not check out. Images from an
   earlier build are first moved out of `dist/` to `$PLEXFIXER_SCRATCH/packaging/old-dmgs/`, so
   `dist/` then holds exactly `Media-Fixer.dmg`, `Media-Fixer-arm64.dmg` and
   `Media-Fixer-x86_64.dmg`, each with a Read Me that names the Macs it runs on.
3. Make the GitHub release `v<version>` and upload all three images under exactly those names.
   GitHub then publishes each asset's SHA-256 (`digest`), which install.sh requires.
4. Write down the published digests (`shasum -a 256 dist/Media-Fixer-*.dmg` must match them).
5. Bump the Homebrew cask. It lives in the tap repository (`homebrew-tap`, `Casks/media-fixer.rb`),
   not in this one. Install the per-chip images, not the universal one:

   ```ruby
   cask "media-fixer" do
     arch arm: "arm64", intel: "x86_64"

     version "2.2.1"
     sha256 arm:   "<sha256 of Media-Fixer-arm64.dmg>",
            intel: "<sha256 of Media-Fixer-x86_64.dmg>"

     url "https://github.com/BryanPuckettGH/media-fixer/releases/download/v#{version}/Media-Fixer-#{arch}.dmg"
     name "Media Fixer"
     desc "Tidies messy movie and TV folders for Plex, Jellyfin, Emby, Kodi and Infuse"
     homepage "https://github.com/BryanPuckettGH/media-fixer"

     depends_on macos: ">= :sonoma"

     app "Media Fixer.app"

     postflight do
       system_command "/usr/bin/xattr", args: ["-dr", "com.apple.quarantine", "#{appdir}/Media Fixer.app"], sudo: false
     end

     zap trash: [
       "~/Library/Application Support/Media Fixer",
       "~/Library/Caches/Media Fixer",
       "~/Library/Preferences/com.southfloridamedia.mediafixer.plist",
     ]
   end
   ```

   Every release: set `version`, and both `sha256` values from step 4 (`arm` = arm64 image,
   `intel` = x86_64 image). Keep `zap` in step with where the app keeps files
   (`~/Library/Caches/Media Fixer` holds the engine's bytecode cache). Then
   `brew audit --cask --strict media-fixer` and `brew install --cask media-fixer` on a test Mac.

## What is inside the app

```
Media Fixer.app/Contents/
  Info.plist                    from MacApp/Packaging/Info.plist
  MacOS/MediaFixer               the SwiftUI app (Apple silicon + Intel)
  Resources/Assets.car          app icon (asset catalog, compiled from AppIcon-1024.png)
  Resources/AppIcon.icns        app icon (older style, as a fallback)
  Resources/engine/plexfixer/   copy of the project's plexfixer/ (no __pycache__)
  Resources/fixes.seed.json     only with --personal-fixes
  Resources/*.bundle            SwiftPM resource bundles, if the app has any
```

Before signing, the script checks that the bundled engine starts (`python3 -m plexfixer --help`)
with every Python 3.9+ it finds, and that every module can be read by the oldest of them. The app
is signed "ad hoc" on purpose. A personal Apple Development certificate doesn't help on other
Macs and can trigger keychain prompts.

## What a Mac needs to run it

- macOS 14 (Sonoma) or later, Apple silicon or Intel.
- **Python 3.9 or newer.** `/usr/bin/python3` works once Apple's free Command Line Tools are
  installed (the app offers to install them); `brew install python` also works.
- Optional: **ffprobe**, to check video quality: `brew install ffmpeg` (Homebrew: https://brew.sh).
- The app is not sandboxed: it runs python3 and ffprobe and moves files on network drives. The
  first time it opens a network drive, an external drive, or the Desktop, Documents or Downloads
  folder, macOS asks for permission, showing the app's name and icon. After a new build is
  installed, macOS may ask again.

Settings and reports live in `~/Library/Application Support/Media Fixer/`. To remove the app, drag it
to the Trash; your movies are not touched.

## First launch (Gatekeeper)

The app is not from the App Store and not notarized. A copy built and installed on this Mac with
the script opens normally. A copy downloaded or copied from the disk image is blocked the first
time; `Read Me First.txt` in the disk image explains this to friends:

- **macOS 15 and later:** open it once, then go to **System Settings > Privacy & Security**,
  click **Open Anyway** next to Media Fixer, and confirm.
- **macOS 14:** right-click (or Control-click) the app, choose **Open**, then **Open** again.

## Artwork

- `swift MacApp/scripts/make-icon.swift` redraws `AppIcon-1024.png` (preview) and `AppIcon.icns`
  (16 to 1024 pixels, @1x and @2x). The asset catalog is made from the PNG at build time.
- `swift MacApp/scripts/make-dmg-background.swift` redraws `dmg-background.tiff` (1x + 2x) and
  `dmg-background.png` (preview). The window size and icon positions are set in `build-app.sh`
  (`DMG_*`) and must match the picture.
- `dmg-window.applescript` (the Finder layout) and `dmg-dsstore.py` (checks the saved layout and
  turns off the tab bar Finder copies from the builder's own settings) are used by `--dmg`.
