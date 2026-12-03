import XCTest
@testable import PlexFixerKit

/// The Python version probe must never write bytecode next to the interpreter (inside the app that
/// breaks the code signature), and config.local.json must never be overwritten when it is unreadable.
final class EngineLocatorTests: XCTestCase {
    var tmp: URL!

    override func setUpWithError() throws {
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pf-locator-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: tmp)
    }

    private func pycacheFolders(under dir: URL) -> [String] {
        guard let e = FileManager.default.enumerator(atPath: dir.path) else { return [] }
        return e.compactMap { $0 as? String }.filter { ($0 as NSString).lastPathComponent == "__pycache__" }
    }

    /// A stand-in python that behaves like a real one with an uncompiled standard library: it writes
    /// lib/encodings/__pycache__ on startup unless bytecode writing is switched off (-B or
    /// PYTHONDONTWRITEBYTECODE, the latter only counted without -E).
    private func makeFakePython() throws -> URL {
        let root = tmp.appendingPathComponent("python-fake")
        let bin = root.appendingPathComponent("bin")
        try FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: root.appendingPathComponent("lib/encodings"), withIntermediateDirectories: true)
        let script = """
        #!/bin/sh
        here="$(cd "$(dirname "$0")/.." && pwd)"
        nobytecode=0; ignore_env=0
        for a in "$@"; do
          case "$a" in -B) nobytecode=1 ;; -E) ignore_env=1 ;; esac
        done
        if [ "$ignore_env" = 0 ] && [ -n "$PYTHONDONTWRITEBYTECODE" ]; then nobytecode=1; fi
        if [ "$nobytecode" = 0 ]; then mkdir -p "$here/lib/encodings/__pycache__"; fi
        echo 3.12
        """
        let py = bin.appendingPathComponent("python3")
        try Data(script.utf8).write(to: py)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: py.path)
        return root
    }

    func testVersionProbeWritesNoBytecodeNextToPython() throws {
        let root = try makeFakePython()
        // A clean environment: the developer's shell may already export PYTHONDONTWRITEBYTECODE,
        // which the app launched from Finder does not have.
        let version = EngineLocator.pythonVersion(root.appendingPathComponent("bin/python3").path, base: ["PATH": "/usr/bin:/bin"])
        XCTAssertEqual(version, "3.12")
        XCTAssertEqual(pycacheFolders(under: root), [], "the probe must run python with -B")
    }

    func testProbeArgumentsAndEnvironment() {
        XCTAssertEqual(Array(EngineLocator.pythonVersionProbeArguments.prefix(3)), ["-B", "-E", "-s"])
        let env = EngineLocator.probeEnvironment(base: ["HOME": "/Users/x", "PYTHONHOME": "/bad", "PYTHONPATH": "/p"])
        XCTAssertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        XCTAssertNil(env["PYTHONHOME"])
        XCTAssertNil(env["PYTHONPATH"])
        XCTAssertTrue(env["PYTHONPYCACHEPREFIX"]?.hasSuffix("Library/Caches/Media Fixer/pycache") ?? false)
    }

    func testEngineEnvironmentKeepsBytecodeOutOfTheApp() {
        let env = EngineLocator.environment(engineDir: URL(fileURLWithPath: "/E"), home: URL(fileURLWithPath: "/H"), base: [:])
        XCTAssertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        XCTAssertEqual(env["PYTHONPYCACHEPREFIX"], EngineLocator.pycachePrefix().path)
        XCTAssertTrue(EngineLocator.pycachePrefix().path.hasSuffix("/Library/Caches/Media Fixer/pycache"))
    }

    /// The real thing: a temp copy of the bundled runtime's python (whose standard library ships
    /// without .pyc files). Uses $PLEXFIXER_TEST_RUNTIME (a folder with python-arm64/python-x86_64,
    /// e.g. fetch-runtime.sh's cache), else $TMPDIR/mediafixer-runtime; skipped when neither exists.
    func testBundledRuntimeProbeLeavesNoPycache() throws {
        let env = ProcessInfo.processInfo.environment
        let cacheDir = env["PLEXFIXER_TEST_RUNTIME"].flatMap { $0.isEmpty ? nil : $0 }
            ?? FileManager.default.temporaryDirectory.appendingPathComponent("mediafixer-runtime").path
        let src = URL(fileURLWithPath: cacheDir).appendingPathComponent("python-\(EngineLocator.runningArchitecture)")
        guard FileManager.default.isExecutableFile(atPath: src.appendingPathComponent("bin/python3").path) else {
            throw XCTSkip("no fetched runtime at \(src.path)")
        }
        let copy = tmp.appendingPathComponent("python-copy")
        try FileManager.default.copyItem(at: src, to: copy)
        for rel in pycacheFolders(under: copy) { try FileManager.default.removeItem(at: copy.appendingPathComponent(rel)) }
        XCTAssertEqual(pycacheFolders(under: copy), [])
        let version = EngineLocator.pythonVersion(copy.appendingPathComponent("bin/python3").path, base: ["PATH": "/usr/bin:/bin", "HOME": NSHomeDirectory()])
        XCTAssertEqual(version, "3.12")
        XCTAssertEqual(pycacheFolders(under: copy), [], "running the bundled python must not write __pycache__ into it")
    }

    func testRealPythonStillReportsItsVersion() throws {
        guard let py = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3"]
            .first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else {
            throw XCTSkip("no Homebrew python3")
        }
        let v = try XCTUnwrap(EngineLocator.pythonVersion(py))
        XCTAssertTrue(v.hasPrefix("3."), v)
    }

    // MARK: config.local.json

    func testLocalConfigRefusesToOverwriteAnUnreadableFile() throws {
        let file = LocalConfig.url(home: tmp)
        let broken = Data(#"{"tmdb_api_key": "abc", "four_k": "#.utf8)
        try broken.write(to: file)
        XCTAssertThrowsError(try LocalConfig.update(home: tmp, ["fanart_api_key": "x"])) { error in
            XCTAssertEqual(error as? LocalConfig.ConfigError, .unreadable(path: file.path))
        }
        XCTAssertEqual(try Data(contentsOf: file), broken, "the unreadable file must be left exactly as it was")
        XCTAssertTrue(LocalConfig.read(home: tmp).isEmpty)

        try Data("[1, 2]".utf8).write(to: file)
        XCTAssertThrowsError(try LocalConfig.update(home: tmp, ["fanart_api_key": "x"]))
        XCTAssertEqual(try String(contentsOf: file, encoding: .utf8), "[1, 2]")
    }

    func testLocalConfigIsCreatedOwnerOnly() throws {
        let home = tmp.appendingPathComponent("new-home")
        try LocalConfig.update(home: home, ["tmdb_api_key": "k"])
        let attrs = try FileManager.default.attributesOfItem(atPath: LocalConfig.url(home: home).path)
        XCTAssertEqual((attrs[.posixPermissions] as? NSNumber)?.intValue, 0o600)
        XCTAssertEqual(LocalConfig.read(home: home)["tmdb_api_key"] as? String, "k")
        let leftovers = try FileManager.default.contentsOfDirectory(atPath: home.path).filter { $0.hasSuffix(".tmp") }
        XCTAssertEqual(leftovers, [])
        // An empty file counts as no settings yet.
        try Data().write(to: LocalConfig.url(home: home))
        try LocalConfig.update(home: home, ["fanart_api_key": "f"])
        XCTAssertEqual(LocalConfig.read(home: home)["fanart_api_key"] as? String, "f")
    }
}
