import XCTest
@testable import PlexFixerKit

/// "Add New Downloads": intake-plan.json decoding, the engine command lines and the quick check.
final class IntakeTests: XCTestCase {
    /// tests/fixtures/intake/intake-plan.json was written by the real engine
    /// (`python3 -B -m plexfixer.intake scan`, paths made neutral); tests/test_intake.py
    /// checks that it still has the fields a fresh plan has.
    static var fixtureURL: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()      // PlexFixerKitTests
            .deletingLastPathComponent()      // Tests
            .deletingLastPathComponent()      // MacApp
            .deletingLastPathComponent()      // the project
            .appendingPathComponent("tests/fixtures/intake/intake-plan.json")
    }

    func testDecodesAGeneratedIntakePlan() throws {
        let plan = try IntakePlan.load(Self.fixtureURL)
        XCTAssertEqual(plan.kind, "intake-plan")
        XCTAssertEqual(plan.version, 1)
        XCTAssertEqual(plan.inbox, "/Media/Downloads")
        XCTAssertEqual(plan.library, "/Media/Movies")
        XCTAssertEqual(plan.target, .plex)
        XCTAssertFalse(plan.differentDrives)
        XCTAssertEqual(plan.items.count, 6)
        XCTAssertEqual(plan.summary.downloads, 6)
        XCTAssertEqual(plan.summary.auto, 1)
        XCTAssertEqual(plan.summary.alreadyInLibrary, 1)

        let matrix = try XCTUnwrap(plan.items.first { $0.src == "The.Matrix.1999.1080p.BluRay.x264-GROUP" })
        XCTAssertEqual(matrix.group, .auto)
        XCTAssertEqual(matrix.dst, "The Matrix (1999) [1080p]")
        XCTAssertEqual(matrix.displayTitle, "The Matrix (1999)")
        XCTAssertEqual(matrix.quality, "1080p")
        XCTAssertEqual(matrix.newVideoName, "The Matrix (1999) [1080p].mkv")
        XCTAssertEqual(Set(matrix.files.map(\.kind)), ["video", "subtitle", "artwork"])
        XCTAssertTrue(matrix.leftBehind.contains { $0.src.hasSuffix("RARBG.txt") })
        XCTAssertEqual(matrix.sizeBytes, matrix.files.reduce(0) { $0 + $1.size })

        let alien = try XCTUnwrap(plan.items.first { $0.src.hasPrefix("Alien.1979") })
        XCTAssertEqual(alien.group, .review)
        XCTAssertTrue(alien.isAlreadyInLibrary)
        XCTAssertEqual(alien.existing.first?.folder, "Alien (1979) [1080p]")
        XCTAssertEqual(alien.existing.first?.quality, "1080p")
        XCTAssertEqual(alien.quality, "4K")

        let up = try XCTUnwrap(plan.items.first { $0.src == "Up.2009.1080p.BluRay" })
        XCTAssertEqual(up.group, .review)
        XCTAssertTrue(up.hasVersions)
        XCTAssertEqual(up.dst, "Up (2009) [1080p]")
        XCTAssertEqual(up.versions?.dst, "Up (2009) [4K]")
        XCTAssertEqual(up.versions?.copies.count, 2)
        XCTAssertEqual(up.versions?.files.first?.dst, "Up (2009) [4K]/Up (2009) - 1080p.mkv")

        let blocked = plan.items(in: .blocked)
        XCTAssertEqual(Set(blocked.map(\.src)), ["Some.Show.S01E02.1080p.WEB.mkv", "Tenet.2020.2160p.WEB.mkv"])
        XCTAssertTrue(blocked.allSatisfy { !$0.canMove && !$0.reasons.isEmpty })
        XCTAssertFalse(plan.leftInInbox.isEmpty)
    }

    func testTicksBecomeIncludeAndExcludeLists() throws {
        let plan = try IntakePlan.load(Self.fixtureURL)
        let matrix = try XCTUnwrap(plan.items.first { $0.group == .auto }).id
        let up = try XCTUnwrap(plan.items.first { $0.src == "Up.2009.1080p.BluRay" }).id
        let tv = try XCTUnwrap(plan.items.first { $0.group == .blocked }).id
        XCTAssertEqual(plan.defaultChoice, [matrix])
        let none = plan.lists(for: plan.defaultChoice)
        XCTAssertEqual(none.include, [])
        XCTAssertEqual(none.exclude, [])
        let changed = plan.lists(for: [up, tv])          // untick the Matrix, tick Up (and a blocked one)
        XCTAssertEqual(changed.include, [up])
        XCTAssertEqual(changed.exclude, [matrix])
        XCTAssertEqual(plan.bytes(for: [up, tv]), plan.items.first { $0.id == up }!.sizeBytes)
    }

    func testToleratesMissingAndBrokenFields() throws {
        let json = """
        {"kind":"intake-plan","items":[{"id":"a.mkv","can_move":true,"status":"auto","files":[{"src":"a.mkv","dst":"A (2000)/A (2000).mkv","size":"10"}, 7]}, "bad"],
         "settings":{"target":"jellyfin"},"summary":{"downloads":"1","different_drives":true},"brand_new":1}
        """
        let plan = try JSONDecoder().decode(IntakePlan.self, from: Data(json.utf8))
        XCTAssertEqual(plan.items.count, 1)
        XCTAssertEqual(plan.items[0].files.count, 1)
        XCTAssertEqual(plan.items[0].sizeBytes, 10)
        XCTAssertEqual(plan.items[0].group, .auto)
        XCTAssertNil(plan.items[0].versions)
        XCTAssertEqual(plan.target, .jellyfin)
        XCTAssertEqual(plan.summary.downloads, 1)
        XCTAssertTrue(plan.summary.differentDrives)
    }

    func testRefusesAnotherKindOfPlan() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pf-intake-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        try Data(#"{"kind":"plan"}"#.utf8).write(to: dir.appendingPathComponent(IntakePlan.fileName))
        XCTAssertThrowsError(try IntakePlan.load(dir))
    }

    func testDecodesTheApplyResult() throws {
        let json = """
        {"kind":"intake-result","method":"copy","added":[{"id":"a","src":"A.2000.mkv","dst":"A (2000)","title":"A"}],
         "skipped":[{"id":"b","src":"B","why":"changed after the scan (scan again)"}],"failed":[],
         "run_dir":"/x/_Plex Fixer Holding/2026-01-01_00-00-00 intake","interrupted":false,"stopped_early":false}
        """
        let r = try JSONDecoder().decode(IntakeResult.self, from: Data(json.utf8))
        XCTAssertEqual(r.method, "copy")
        XCTAssertEqual(r.added.map(\.dst), ["A (2000)"])
        XCTAssertEqual(r.skipped.first?.why, "changed after the scan (scan again)")
        XCTAssertTrue(r.runDir!.hasSuffix(" intake"))
    }

    func testScanArgumentsFollowTheNamingSettings() {
        let plain = EngineArgs.intakeScan(downloads: "/D", library: "/M", out: "/R", options: ScanOptions(),
                                          ffprobe: nil)
        XCTAssertEqual(plain, ["-B", "-m", "plexfixer.intake", "scan", "/D", "--library", "/M", "--out", "/R",
                               "--no-probe", "--min-quality", "720", "--json-progress"])
        var o = ScanOptions()
        o.target = .jellyfin
        o.qualityTags = false
        o.idTag = .imdb
        o.useCollections = false
        o.minQuality = 480
        let custom = EngineArgs.intakeScan(downloads: "/D", library: "/M", out: nil, options: o, ffprobe: "/bin/ffprobe")
        XCTAssertEqual(custom, ["-B", "-m", "plexfixer.intake", "scan", "/D", "--library", "/M",
                                "--ffprobe", "/bin/ffprobe", "--target", "jellyfin", "--no-quality-tags",
                                "--id-tag", "imdb", "--no-collections", "--json-progress"])
        o.useCollections = true
        o.collectionMin = 3
        XCTAssertTrue(EngineArgs.intakeScan(downloads: "/D", library: "/M", out: nil, options: o, ffprobe: nil)
            .joined(separator: " ").contains("--collection-min 3"))
    }

    func testApplyAndUndoArguments() {
        XCTAssertEqual(EngineArgs.intakeApply(report: "/R", yes: true, includeFile: "/R/i.json", excludeFile: nil),
                       ["-B", "-m", "plexfixer.intake", "apply", "/R", "--yes", "--include", "/R/i.json", "--json-progress"])
        XCTAssertEqual(EngineArgs.intakeApply(report: "/R", yes: false, includeFile: nil, excludeFile: "/R/e.json"),
                       ["-B", "-m", "plexfixer.intake", "apply", "/R", "--exclude", "/R/e.json", "--json-progress"])
        XCTAssertEqual(EngineArgs.intakeUndo(runDir: "/H/run"),
                       ["-B", "-m", "plexfixer.intake", "undo", "/H/run", "--yes", "--json-progress"])
    }

    func testQuickCountOfNewDownloads() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent("pf-inbox-\(UUID().uuidString)")
        try fm.createDirectory(at: dir.appendingPathComponent("Heat.1995.1080p"), withIntermediateDirectories: true)
        try fm.createDirectory(at: dir.appendingPathComponent("incomplete"), withIntermediateDirectories: true)
        try fm.createDirectory(at: dir.appendingPathComponent(".hidden"), withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }
        for name in ["Up.2009.mkv", "Dune.2021.mkv.part", "notes.txt", ".DS_Store"] {
            fm.createFile(atPath: dir.appendingPathComponent(name).path, contents: Data())
        }
        XCTAssertEqual(IntakeInbox.countNewItems(in: dir), 2)
        XCTAssertEqual(IntakeInbox.countNewItems(in: dir.appendingPathComponent("missing")), 0)
    }
}
