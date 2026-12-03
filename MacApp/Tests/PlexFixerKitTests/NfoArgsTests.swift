import XCTest
@testable import PlexFixerKit

final class NfoArgsTests: XCTestCase {
    func testNfoWriteArguments() {
        XCTAssertEqual(EngineArgs.nfoWrite(report: "/r/My Report", target: .kodi),
                       ["-B", "-m", "plexfixer.nfo_write", "fetch", "/r/My Report", "--target", "kodi", "--yes", "--json-progress"])
        XCTAssertEqual(EngineArgs.nfoWrite(report: "/r", target: nil, yes: false),
                       ["-B", "-m", "plexfixer.nfo_write", "fetch", "/r", "--json-progress"])
        XCTAssertEqual(EngineArgs.nfoWrite(report: "/r", target: .jellyfin),
                       ["-B", "-m", "plexfixer.nfo_write", "fetch", "/r", "--target", "jellyfin", "--yes", "--json-progress"])
    }

    func testNfoUndoArguments() {
        XCTAssertEqual(EngineArgs.nfoUndo(runDir: "/H/2026-12-03_10-00-00 nfo"),
                       ["-B", "-m", "plexfixer.nfo_write", "undo", "/H/2026-12-03_10-00-00 nfo", "--yes", "--json-progress"])
        XCTAssertEqual(EngineArgs.nfoUndo(runDir: "/H/x", yes: false),
                       ["-B", "-m", "plexfixer.nfo_write", "undo", "/H/x", "--json-progress"])
    }

    func testOnlyKodiJellyfinAndEmbyGetInfoFiles() {
        XCTAssertEqual(EngineArgs.nfoTargets, [.kodi, .jellyfin, .emby])
        for target in MediaTarget.allCases {
            let got = EngineArgs.nfoTarget(planSettings: ["target": .string(target.rawValue)])
            XCTAssertEqual(got, [.kodi, .jellyfin, .emby].contains(target) ? target : nil, target.rawValue)
        }
        XCTAssertEqual(EngineArgs.nfoTarget(planSettings: ["target": .string("Kodi")]), .kodi)
        XCTAssertNil(EngineArgs.nfoTarget(planSettings: [:]), "an old report without a target is Plex")
        XCTAssertNil(EngineArgs.nfoTarget(planSettings: ["target": .string("something")]))
    }

    func testTargetComesFromTheDecodedPlan() throws {
        let json = #"{"root":"/M","settings":{"target":"emby","library_type":"movies"},"scan":{"units":[]},"layout":[]}"#
        let plan = try JSONDecoder().decode(Plan.self, from: Data(json.utf8))
        XCTAssertEqual(EngineArgs.nfoTarget(planSettings: plan.settings), .emby)
    }

    func testDoneEventSummaryBecomesOutcomeLines() throws {
        let line = #"{"event":"done","command":"nfo-fetch","exit":0,"report_dir":"/r","preview":false,"run_dir":"/H/2026-12-03_10-00-00 nfo","journal":"/H/2026-12-03_10-00-00 nfo/plex-fixer-nfo-undo.jsonl","summary":{"files_wanted":3,"skipped_items":4,"already_there":2,"created":3,"failed":0,"skipped_files":1,"interrupted":false}}"#
        guard case .done(let d)? = EventParser.parse(line: line) else { return XCTFail("not a done event") }
        XCTAssertEqual(d.command, "nfo-fetch")
        XCTAssertEqual(d.runDir, "/H/2026-12-03_10-00-00 nfo")
        let s = NfoRunSummary(summary: d.summary)
        XCTAssertEqual(s, NfoRunSummary(created: 3, alreadyThere: 2, leftAlone: 4, failed: 0, skippedFiles: 1))
        XCTAssertEqual(s.headline, "Added 3 info files (.nfo).")
        XCTAssertEqual(s.lines.count, 4)
        XCTAssertTrue(s.lines[1].hasPrefix("2 already had one"))
        XCTAssertTrue(s.lines[2].hasPrefix("5 were left alone"))
        XCTAssertTrue(s.lines.last!.contains("undo"))
    }

    func testOneFileAndInterrupted() {
        let s = NfoRunSummary(summary: ["created": .number(1), "failed": .number(2)], interrupted: true)
        XCTAssertEqual(s.headline, "Added 1 info file (.nfo).")
        XCTAssertTrue(s.lines.contains("2 could not be written."))
        XCTAssertTrue(s.lines.contains { $0.contains("stopped early") })
    }
}
