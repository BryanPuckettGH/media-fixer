"""Regression tests for the release packaging: MacApp/scripts/build-app.sh and install.sh.

Nothing here builds the real app, launches it, touches /Applications or uses the network:
build-app.sh is sourced in its function-library mode (MEDIAFIXER_BUILD_APP_LIB=1) or stopped
before it builds anything, and `open`, `swift` and `curl` are replaced by small fake commands
on PATH. Every folder is a temporary one.
"""

import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_APP = ROOT / "MacApp" / "scripts" / "build-app.sh"
INSTALL_SH = ROOT / "install.sh"
PACKAGING = ROOT / "MacApp" / "Packaging"
README_TEMPLATE = PACKAGING / "Read Me First.txt"
PACKAGING_README = PACKAGING / "README.md"

ON_MAC = sys.platform == "darwin"


def _write_exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + textwrap.dedent(body))
    path.chmod(0o755)


def _make_fake_app(parent: Path, bundle_id: str = "com.southfloridamedia.mediafixer") -> Path:
    """A tiny ad-hoc signed 'Media Fixer.app' whose executable is a shell script."""
    app = parent / "Media Fixer.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    with open(app / "Contents" / "Info.plist", "wb") as fh:
        plistlib.dump({
            "CFBundleIdentifier": bundle_id,
            "CFBundleExecutable": "MediaFixer",
            "CFBundleName": "Media Fixer",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": "9.9.9",
        }, fh)
    _write_exe(app / "Contents" / "MacOS" / "MediaFixer", "exit 0\n")
    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True,
                   capture_output=True, timeout=60)
    return app


class _TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mf-packaging-test-")).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        # Safety net: no test may ever start a real Swift build (tests that need swift replace this).
        _write_exe(self.bin / "swift", 'echo "swift must not run in these tests" >&2\nexit 1\n')

    def tearDown(self):
        for dirpath, dirnames, _ in os.walk(self.tmp):
            for d in dirnames:
                try:
                    os.chmod(os.path.join(dirpath, d), 0o755)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra):
        env = {
            "HOME": str(self.tmp / "home"),
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "TMPDIR": str(self.tmp) + "/",
            "LANG": "en_US.UTF-8",
        }
        (self.tmp / "home").mkdir(exist_ok=True)
        env.update({k: str(v) for k, v in extra.items()})
        return env


@unittest.skipUnless(ON_MAC, "macOS packaging scripts")
class BuildAppLibCase(_TempDirCase):
    """Runs a snippet of bash with build-app.sh's functions loaded."""

    def setUp(self):
        super().setUp()
        self.scratch = self.tmp / "scratch"
        self.scratch.mkdir()

    def run_lib(self, snippet, timeout=120, **env):
        script = (
            "set -euo pipefail\n"
            f"MEDIAFIXER_BUILD_APP_LIB=1 source {self._q(BUILD_APP)}\n"
            + textwrap.dedent(snippet)
        )
        return subprocess.run(
            ["/bin/bash", "-c", script],
            env=self.env(PLEXFIXER_SCRATCH=self.scratch, **env),
            capture_output=True, text=True, timeout=timeout,
        )

    @staticmethod
    def _q(path):
        return "'" + str(path).replace("'", "'\\''") + "'"


# ---------------------------------------------------------------------------------------------
# Bug 14: the release check passed when the app crashed on launch.

FAKE_OPEN = r'''
shots="" ; mode="${FAKE_OPEN_MODE:-about}"
while [ $# -gt 0 ]; do
  case "$1" in
    --env) case "$2" in PLEXFIXER_APP_SNAPSHOT_DIR=*) shots="${2#*=}" ;; esac; shift 2 ;;
    *) shift ;;
  esac
done
echo "$mode" >>"$FAKE_OPEN_LOG"
case "$mode" in
  about) printf png >"$shots/about.png"; exit 0 ;;
  crash) printf '{"procName":"MediaFixer"}\n' >"$PLEXFIXER_CRASH_REPORT_DIR/MediaFixer-2026-12-03-101010.ips"; exit 0 ;;
  silent) exit 0 ;;
  fail) echo "LSOpenURLsWithRole() failed with error -10810" >&2; exit 1 ;;
  hang) exec sleep 20 ;;
  hang-with-shot) printf png >"$shots/about.png"; exec sleep 20 ;;
esac
'''


class ReleaseCheckTests(BuildAppLibCase):
    def setUp(self):
        super().setUp()
        _write_exe(self.bin / "open", FAKE_OPEN)
        self.app = _make_fake_app(self.tmp / "built")
        self.crash_dir = self.tmp / "DiagnosticReports"
        self.crash_dir.mkdir()
        self.open_log = self.tmp / "open.log"

    def check(self, mode, gui="1"):
        return self.run_lib(
            f'WORK="$PLEXFIXER_SCRATCH/packaging"; mkdir -p "$WORK"\n'
            f'release_check {self._q(self.app)} "test"\n',
            FAKE_OPEN_MODE=mode, FAKE_OPEN_LOG=self.open_log,
            PLEXFIXER_RELEASE_CHECK_GUI=gui, PLEXFIXER_CRASH_REPORT_DIR=self.crash_dir,
            PLEXFIXER_CRASH_REPORT_WAIT=1, PLEXFIXER_RELEASE_CHECK_TIMEOUT=3,
        )

    def test_about_window_drawn_passes(self):
        r = self.check("about")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("drew its About window", r.stdout)
        self.assertEqual(self.open_log.read_text().split(), ["about"])

    def test_crash_report_fails_and_names_report(self):
        r = self.check("crash")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("CRASHED", r.stderr)
        self.assertIn("MediaFixer-2026-12-03-101010.ips", r.stderr)

    def test_old_crash_report_is_ignored(self):
        old = self.crash_dir / "MediaFixer-2020-01-01-000000.ips"
        old.write_text("{}")
        os.utime(old, (1_000_000_000, 1_000_000_000))
        r = self.check("about")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_quit_without_snapshot_fails_in_desktop_session(self):
        r = self.check("silent", gui="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("quit without drawing its About window", r.stderr)
        self.assertIn("crashed on launch", r.stderr)

    def test_quit_without_snapshot_only_warns_without_desktop(self):
        r = self.check("silent", gui="0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no desktop session", r.stderr)

    def test_open_failure_fails_with_its_status(self):
        r = self.check("fail")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could not launch", r.stderr)
        self.assertIn("status 1", r.stderr)
        self.assertIn("LSOpenURLsWithRole", r.stderr)

    def test_hang_without_window_is_a_timeout_not_a_crash(self):
        r = self.check("hang")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("hung on launch", r.stderr)
        self.assertNotIn("CRASHED", r.stderr)

    def test_slow_quit_after_drawing_only_warns(self):
        r = self.check("hang-with-shot")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("did not quit on its own", r.stderr)


# ---------------------------------------------------------------------------------------------
# Bug 15: a --dmg release build silently fell back to one chip and left stale images in dist/.

FAKE_SWIFT = r'''
echo "swift $*" >>"$FAKE_SWIFT_LOG"
n=0; for a in "$@"; do [ "$a" = "--arch" ] && n=$((n + 1)); done
[ "$n" -le 1 ] || { echo "error: x86_64 SDK missing" >&2; exit 1; }
exit 0
'''


class ArchFallbackTests(BuildAppLibCase):
    def setUp(self):
        super().setUp()
        _write_exe(self.bin / "swift", FAKE_SWIFT)
        self.swift_log = self.tmp / "swift.log"
        self.native = subprocess.run(["uname", "-m"], capture_output=True, text=True).stdout.strip()

    def build(self, strict):
        return self.run_lib(
            f'ARCHS="arm64 x86_64"; STRICT_ARCHS={strict}\n'
            'build_swift\necho "ARCHS=$ARCHS"\n',
            FAKE_SWIFT_LOG=self.swift_log,
        )

    def test_release_build_does_not_fall_back(self):
        r = self.build(1)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not fall back", r.stderr)
        self.assertEqual(len(self.swift_log.read_text().splitlines()), 1)

    def test_plain_build_still_falls_back(self):
        r = self.build(0)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"ARCHS={self.native}", r.stdout)

    def test_missing_arch_in_binary_fails_release_build(self):
        r = self.run_lib('ARCHS="arm64 x86_64"; STRICT_ARCHS=1\ncheck_built_archs "arm64"\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("x86_64 is missing", r.stderr)
        r = self.run_lib('ARCHS="arm64 x86_64"; STRICT_ARCHS=1\ncheck_built_archs "x86_64 arm64"\necho ok\n')
        self.assertEqual(r.returncode, 0, r.stderr)

    def _run_script(self, args, **env):
        pkg = self.tmp / "pkg"
        pkg.mkdir(exist_ok=True)
        (pkg / "Package.swift").write_text("// swift-tools-version:5.9\n")
        return subprocess.run(
            ["/bin/bash", str(BUILD_APP), *args],
            env=self.env(PLEXFIXER_SCRATCH=self.scratch, PLEXFIXER_PACKAGE_PATH=pkg,
                         PLEXFIXER_DIST_DIR=self.tmp / "dist", FAKE_SWIFT_LOG=self.swift_log, **env),
            capture_output=True, text=True, timeout=300,
        )

    def test_dmg_flag_makes_the_whole_script_strict(self):
        r = self._run_script(["--dmg", "--no-runtime"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not fall back", r.stderr)
        self.assertEqual(len(self.swift_log.read_text().splitlines()), 1)

    def test_release_check_env_makes_the_whole_script_strict(self):
        r = self._run_script(["--no-runtime"], PLEXFIXER_RELEASE_CHECK=1)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not fall back", r.stderr)

    def test_old_images_are_moved_aside_before_new_ones(self):
        dist = self.tmp / "dist"
        dist.mkdir()
        for name in ["Media-Fixer.dmg", "Media-Fixer-x86_64.dmg", "Media-Fixer-arm64.dmg",
                     ".Media-Fixer-arm64.dmg.partial", "Media Fixer (personal).dmg", "notes.txt"]:
            (dist / name).write_text(name)
        r = self.run_lib(
            f'DIST_DIR={self._q(dist)}; DMG_BASE="Media-Fixer"; WORK="$PLEXFIXER_SCRATCH/packaging"\n'
            'move_aside_old_dmgs\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(p.name for p in dist.iterdir()),
                         ["Media Fixer (personal).dmg", "notes.txt"])
        moved = list((self.scratch / "packaging" / "old-dmgs").glob("*/*"))
        self.assertEqual(sorted(p.name for p in moved),
                         [".Media-Fixer-arm64.dmg.partial", "Media-Fixer-arm64.dmg",
                          "Media-Fixer-x86_64.dmg", "Media-Fixer.dmg"])

    def test_dmg_step_moves_old_images_first(self):
        text = BUILD_APP.read_text()
        block = text[text.index('if [ "$DO_DMG" = 1 ]; then\n    move_aside_old_dmgs'):]
        self.assertLess(block.index("move_aside_old_dmgs"), block.index("make_dmg "))


# ---------------------------------------------------------------------------------------------
# Bug 19: the arm64-only disk image shipped a Read Me saying it runs on Intel.

class ReadMeVariantTests(BuildAppLibCase):
    def readme(self, variant, base="Media-Fixer"):
        out = self.tmp / f"readme-{variant}.txt"
        r = self.run_lib(f'DMG_BASE="{base}"\nwrite_dmg_readme {self._q(out)} {variant}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        return out.read_text()

    def test_template_has_one_chip_note(self):
        text = README_TEMPLATE.read_text()
        self.assertEqual(len(re.findall(r"(?m)^\s*@CHIP_NOTE@\s*$", text)), 1)
        self.assertNotIn("Apple silicon or Intel", text)

    def test_universal(self):
        text = self.readme("universal")
        self.assertIn("Apple silicon or Intel", text)
        self.assertNotIn("@CHIP_NOTE@", text)

    def test_arm64_does_not_claim_intel(self):
        text = self.readme("arm64")
        self.assertNotIn("Apple silicon or Intel", text)
        self.assertNotIn("@CHIP_NOTE@", text)
        self.assertIn("does NOT run on Intel", text)
        self.assertIn('"Media-Fixer.dmg"', text)

    def test_x86_64_points_apple_silicon_elsewhere(self):
        text = self.readme("x86_64")
        self.assertNotIn("Apple silicon or Intel", text)
        self.assertIn("Intel Macs only", text)
        self.assertIn('"Media-Fixer-arm64.dmg"', text)
        self.assertIn('"Media-Fixer.dmg"', text)

    def test_personal_build_names_personal_images(self):
        text = self.readme("arm64", base="Media Fixer (personal)")
        self.assertIn('"Media Fixer (personal).dmg"', text)

    def test_every_image_gets_its_variant(self):
        text = BUILD_APP.read_text()
        self.assertIn('make_dmg "$APP" "$DMG_BASE.dmg" universal', text)
        self.assertIn('make_dmg "$WORK/thin-$arch/$APP_NAME.app" "$DMG_BASE-$arch.dmg" "$arch"', text)
        self.assertIn('make_dmg "$APP" "$DMG_BASE-${BUILT_ARCHS// /}.dmg" "${BUILT_ARCHS// /}"', text)
        self.assertIn('write_dmg_readme "$DMG_ROOT/$README_NAME" "$variant"', text)


# ---------------------------------------------------------------------------------------------
# Bugs 17 and 18: install.sh

FAKE_CURL = r'''
out=""; url=""; wfmt=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -w) wfmt="$2"; shift 2 ;;
    -A | -H | --max-time) shift 2 ;;
    -*) shift ;;
    *) url="$1"; shift ;;
  esac
done
case "$url" in
  *api.github.com*)
    echo "API $url" >>"$FAKE_CURL_LOG"
    case "${FAKE_API:-ratelimit}" in
      ratelimit) printf '{"message":"API rate limit exceeded for 1.2.3.4."}' >"$out"
                 [ -n "$wfmt" ] && printf 403; exit 0 ;;
      offline) [ -n "$wfmt" ] && printf 000; exit 6 ;;
    esac ;;
  *)
    echo "DOWNLOAD $url" >>"$FAKE_CURL_LOG"
    printf 'not a disk image' >"$out"
    [ -n "$wfmt" ] && printf 200; exit 0 ;;
esac
'''


@unittest.skipUnless(ON_MAC, "macOS installer")
class InstallerTests(_TempDirCase):
    def setUp(self):
        super().setUp()
        _write_exe(self.bin / "curl", FAKE_CURL)
        self.curl_log = self.tmp / "curl.log"
        self.curl_log.write_text("")
        self.arch = "arm64" if subprocess.run(
            ["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True
        ).stdout.strip() == "1" else "x86_64"

    def install(self, **env):
        base = dict(MEDIAFIXER_INSTALL_NO_OPEN=1, MEDIAFIXER_INSTALL_NO_FINDER=1, FAKE_CURL_LOG=self.curl_log)
        base.update(env)
        return subprocess.run(["/bin/bash", str(INSTALL_SH)], env=self.env(**base),
                              capture_output=True, text=True, timeout=300)

    # -- bug 17 --
    def test_rate_limit_fails_before_downloading(self):
        r = self.install(MEDIAFIXER_INSTALL_DEST=self.tmp / "apps", FAKE_API="ratelimit")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rate limit", r.stderr)
        self.assertIn("Nothing was downloaded", r.stderr)
        self.assertNotIn("DOWNLOAD", self.curl_log.read_text())
        self.assertIn("API", self.curl_log.read_text())

    def test_offline_fails_before_downloading(self):
        r = self.install(MEDIAFIXER_INSTALL_DEST=self.tmp / "apps", FAKE_API="offline")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rate limit", r.stderr)
        self.assertNotIn("DOWNLOAD", self.curl_log.read_text())

    def test_release_without_digest_fails_before_downloading(self):
        rel = self.tmp / "release.json"
        rel.write_text(json.dumps({"tag_name": "v2.1.0", "assets": [
            {"name": f"Media-Fixer-{self.arch}.dmg",
             "browser_download_url": f"https://example.invalid/Media-Fixer-{self.arch}.dmg"}]}))
        r = self.install(MEDIAFIXER_INSTALL_DEST=self.tmp / "apps", MEDIAFIXER_INSTALL_RELEASE_JSON=rel)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no checksum", r.stderr)
        self.assertIn("Nothing was downloaded", r.stderr)
        self.assertEqual(self.curl_log.read_text(), "")

    def test_allow_unverified_still_downloads(self):
        r = self.install(MEDIAFIXER_INSTALL_DEST=self.tmp / "apps", FAKE_API="ratelimit",
                         MEDIAFIXER_ALLOW_UNVERIFIED=1)
        self.assertNotEqual(r.returncode, 0)   # the fake download is not a disk image
        self.assertIn("DOWNLOAD", self.curl_log.read_text())

    # -- bug 18 --
    def _dmg_and_release(self):
        src = self.tmp / "dmg-src"
        src.mkdir()
        _make_fake_app(src)
        dmg = self.tmp / f"Media-Fixer-{self.arch}.dmg"
        subprocess.run(["hdiutil", "create", "-quiet", "-srcfolder", str(src), "-volname", "Media Fixer",
                        "-format", "UDZO", "-ov", str(dmg)], check=True, timeout=120)
        digest = hashlib.sha256(dmg.read_bytes()).hexdigest()
        rel = self.tmp / "release.json"
        rel.write_text(json.dumps({"tag_name": "v2.1.0", "assets": [
            {"name": dmg.name, "browser_download_url": f"https://example.invalid/{dmg.name}",
             "digest": f"sha256:{digest}"}]}))
        return dmg, rel

    def test_non_admin_with_existing_shared_copy_is_warned(self):
        dmg, rel = self._dmg_and_release()
        system = self.tmp / "SystemApplications"
        system.mkdir()
        old = _make_fake_app(system)
        system.chmod(0o555)   # this account cannot change it
        r = self.install(MEDIAFIXER_INSTALL_SYSTEM_DIR=system, MEDIAFIXER_INSTALL_DMG=dmg,
                         MEDIAFIXER_INSTALL_RELEASE_JSON=rel)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "home" / "Applications" / "Media Fixer.app").is_dir())
        self.assertTrue(old.is_dir())
        self.assertNotIn("Done!", r.stdout)
        self.assertIn("older copy is still in", r.stdout)
        self.assertIn("administrator", r.stderr)
        self.assertIn(str(old), r.stderr)
        self.assertEqual(self.curl_log.read_text(), "")

    def test_non_admin_without_shared_copy_is_quiet(self):
        dmg, rel = self._dmg_and_release()
        system = self.tmp / "SystemApplications"
        system.mkdir()
        system.chmod(0o555)
        r = self.install(MEDIAFIXER_INSTALL_SYSTEM_DIR=system, MEDIAFIXER_INSTALL_DMG=dmg,
                         MEDIAFIXER_INSTALL_RELEASE_JSON=rel)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Done!", r.stdout)
        self.assertNotIn("administrator", r.stderr)


# ---------------------------------------------------------------------------------------------
# Bug 16: the release steps must include the Homebrew cask bump (per chip, with the caches folder).

class CaskReleaseStepTests(unittest.TestCase):
    def test_readme_has_per_arch_cask_for_this_version(self):
        text = PACKAGING_README.read_text()
        with open(PACKAGING / "Info.plist", "rb") as fh:
            version = plistlib.load(fh)["CFBundleShortVersionString"]
        start = text.index('cask "media-fixer" do')
        cask = text[start:text.index("```", start)]
        self.assertIn(f'version "{version}"', cask)
        self.assertIn('arch arm: "arm64", intel: "x86_64"', cask)
        self.assertRegex(cask, r'sha256 arm:\s+"[^"]+",\s*\n\s*intel:\s+"[^"]+"')
        self.assertIn("/releases/download/v#{version}/Media-Fixer-#{arch}.dmg", cask)
        self.assertIn('"~/Library/Caches/Media Fixer"', cask)
        self.assertIn('"~/Library/Application Support/Media Fixer"', cask)


if __name__ == "__main__":
    unittest.main()
