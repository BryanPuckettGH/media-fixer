import XCTest
@testable import PlexFixerKit

final class HistoryKindsTests: XCTestCase {
    private func run(_ json: String) -> HistoryRun {
        HistoryRun.decodeList(Data("[\(json)]".utf8))!.first!
    }

    func testUndoModuleForEveryKind() {
        let expected = ["cleanup": "plexfixer", "tidy": "plexfixer", "tv": "plexfixer.tv",
                        "split": "plexfixer.split", "intake": "plexfixer.intake",
                        "artwork": "plexfixer.artwork", "nfo": "plexfixer.nfo_write"]
        for (kind, module) in expected {
            let dir = "/V/_Plex Fixer Holding/2026-11-01_10-00-00 \(kind)"
            XCTAssertEqual(EngineArgs.undoModule(kind: kind), module, kind)
            XCTAssertEqual(EngineArgs.undo(runDir: dir, kind: kind),
                           ["-B", "-m", module, "undo", dir, "--yes", "--json-progress"], kind)
            XCTAssertEqual(run(#"{"run_dir":"\#(dir)","kind":"\#(kind)"}"#).undoModule, module, kind)
        }
        XCTAssertEqual(EngineArgs.undo(runDir: "/r", kind: "SPLIT", yes: false),
                       ["-B", "-m", "plexfixer.split", "undo", "/r", "--json-progress"])
        // Unknown kinds: the main engine, or the TV engine for a "... tv" folder.
        XCTAssertEqual(EngineArgs.undoModule(kind: "future"), "plexfixer")
        XCTAssertEqual(EngineArgs.undoModule(kind: "future", runDir: "/H/2026-01-01_10-00-00 tv"), "plexfixer.tv")
    }

    func testOldUndoWrapperStillWorks() {
        XCTAssertEqual(EngineArgs.undo(runDir: "/r", tv: true),
                       ["-B", "-m", "plexfixer.tv", "undo", "/r", "--yes", "--json-progress"])
        XCTAssertEqual(EngineArgs.undo(runDir: "/r", tv: false, yes: false),
                       ["-B", "-m", "plexfixer", "undo", "/r", "--json-progress"])
    }

    func testKindTitles() {
        let titles = ["cleanup": "Clean-up", "tidy": "Rename & organize", "tv": "TV shows clean-up",
                      "artwork": "Artwork download", "split": "Moved TV shows out",
                      "intake": "Added new downloads", "nfo": "Wrote info files"]
        for (kind, title) in titles {
            XCTAssertEqual(run(#"{"run_dir":"/H/x","kind":"\#(kind)"}"#).kindTitle, title, kind)
        }
    }

    func testFriendlyTitles() {
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"tidy","items":40,"movies":28,"renamed":40}"#).friendlyTitle,
                       "Renamed 28 movies")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"tidy","items":31,"movies":28,"renamed":29,"parked":2}"#).friendlyTitle,
                       "Renamed 28 movies, moved 2 items to the holding folder")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"cleanup","items":15,"bytes":9}"#).friendlyTitle,
                       "Moved 15 items to the holding folder")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"cleanup","items":1}"#).friendlyTitle,
                       "Moved 1 item to the holding folder")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"split","items":9,"shows":4}"#).friendlyTitle,
                       "Moved 4 TV shows out")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"intake","items":5,"movies":2}"#).friendlyTitle,
                       "Added 2 new movies")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"nfo","items":12}"#).friendlyTitle,
                       "Wrote 12 info files")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"split","items":0}"#).friendlyTitle,
                       "Moved TV shows out")
    }

    func testSizeIsHiddenForTidyRuns() {
        XCTAssertFalse(run(#"{"run_dir":"/H/a","kind":"tidy","bytes":5000}"#).showsSize)
        XCTAssertTrue(run(#"{"run_dir":"/H/a","kind":"cleanup","bytes":5000}"#).showsSize)
        XCTAssertFalse(run(#"{"run_dir":"/H/a","kind":"cleanup","bytes":0}"#).showsSize)
    }

    func testDecodesExtraFields() {
        let r = run(#"{"run_dir":"/H/2026-11-05_09-00-00 split","kind":"split","created_at":"2026-11-05T09:00:00","items":3,"shows":2,"bytes":12500,"undone":false,"undone_items":1,"problem":"oops"}"#)
        XCTAssertEqual(r.shows, 2)
        XCTAssertEqual(r.undoneItems, 1)
        XCTAssertEqual(r.problem, "oops")
        XCTAssertEqual(r.folderName, "2026-11-05_09-00-00 split")
        XCTAssertNotNil(r.date)
    }

    func testAge() {
        let r = run(#"{"run_dir":"/H/a","kind":"cleanup","created_at":"2026-11-01T10:00:00"}"#)
        let later = r.date!.addingTimeInterval(3 * 86_400)
        XCTAssertFalse(r.ageText(now: later).isEmpty)
        XCTAssertEqual(r.ageText(now: r.date!.addingTimeInterval(5)), "just now")
        XCTAssertEqual(run(#"{"run_dir":"/H/a","kind":"cleanup"}"#).ageText(), "")
    }

    func testOnlyRunFoldersInsideTheHoldingFolderCanBeTrashed() {
        let holding = "/Volumes/Media/_Plex Fixer Holding"
        XCTAssertTrue(HoldingTrash.isRunFolder(holding + "/2026-11-01_10-00-00 cleanup", holdingDir: holding))
        XCTAssertTrue(HoldingTrash.isRunFolder(holding + "/2026-11-01_10-00-00 cleanup/", holdingDir: holding + "/"))
        XCTAssertTrue(HoldingTrash.isRunFolder(holding + "/2026-11-01_10-00-00 split"))
        // Not the holding folder itself, nothing deeper, nothing outside, no tricks.
        XCTAssertFalse(HoldingTrash.isRunFolder(holding, holdingDir: holding))
        XCTAssertFalse(HoldingTrash.isRunFolder(holding + "/run/inner", holdingDir: holding))
        XCTAssertFalse(HoldingTrash.isRunFolder("/Volumes/Media/Movies", holdingDir: holding))
        XCTAssertFalse(HoldingTrash.isRunFolder("/Volumes/Media/Movies"))
        XCTAssertFalse(HoldingTrash.isRunFolder(holding + "/../Movies", holdingDir: holding))
        XCTAssertFalse(HoldingTrash.isRunFolder(holding + "/../Movies"))
        XCTAssertFalse(HoldingTrash.isRunFolder(holding + "x/run", holdingDir: holding))
        XCTAssertFalse(HoldingTrash.isRunFolder("relative/_Plex Fixer Holding/run"))
        XCTAssertFalse(HoldingTrash.isRunFolder(""))
        XCTAssertFalse(HoldingTrash.isRunFolder("/_Plex Fixer Holding/..", holdingDir: ""))
    }

    func testTrashRefusesAnythingElse() {
        XCTAssertThrowsError(try HoldingTrash.trash(runDir: "/Volumes/Media/Movies")) { error in
            XCTAssertEqual(error as? HoldingTrash.Failure, .notARunFolder("/Volumes/Media/Movies"))
        }
        let gone = NSTemporaryDirectory() + "pf-hist-\(UUID().uuidString)/_Plex Fixer Holding/2026-01-01_10-00-00 cleanup"
        XCTAssertThrowsError(try HoldingTrash.trash(runDir: gone)) { error in
            XCTAssertEqual(error as? HoldingTrash.Failure, .missing(gone))
        }
    }

    func testOldRunsSummary() {
        let now = DateParsing.parse("2026-12-01T10:00:00")!
        let runs = [run(#"{"run_dir":"/H/a","kind":"cleanup","created_at":"2026-10-01T10:00:00","bytes":80000000000}"#),
                    run(#"{"run_dir":"/H/b","kind":"cleanup","created_at":"2026-10-02T10:00:00","bytes":4000000000}"#),
                    run(#"{"run_dir":"/H/c","kind":"cleanup","created_at":"2026-10-02T10:00:00","bytes":7,"undone":true}"#),
                    run(#"{"run_dir":"/H/d","kind":"cleanup","created_at":"2026-11-25T10:00:00","bytes":9}"#)]
        let old = HoldingTrash.oldRuns(runs, olderThanDays: 30, now: now)
        XCTAssertEqual(old.count, 2)
        XCTAssertEqual(old.bytes, 84_000_000_000)
    }
}
