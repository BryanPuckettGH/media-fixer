import XCTest
@testable import PlexFixerKit

/// Regression checks for app state in AppModel and the stores (the SwiftUI app target).
///
/// The test target links only PlexFixerKit (the app is an executable target), so these
/// tests read the app's Swift sources and check that each fix is wired in where it has
/// to be: they fail if a later change drops one of the guards again.
final class AppStateRegressionTests: XCTestCase {
    private static var appSources: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()      // PlexFixerKitTests
            .deletingLastPathComponent()      // Tests
            .deletingLastPathComponent()      // MacApp
            .appendingPathComponent("Sources/MediaFixer")
    }

    private func source(_ file: String) throws -> String {
        let url = Self.appSources.appendingPathComponent(file)
        guard FileManager.default.fileExists(atPath: url.path) else { throw XCTSkip("\(file) is not next to the tests") }
        return try String(contentsOf: url, encoding: .utf8)
    }

    /// The text of the first declaration that starts with `signature`, up to its matching
    /// closing brace (comments and strings in these files do not hold unbalanced braces).
    private func body(of signature: String, in text: String, file: StaticString = #filePath, line: UInt = #line) -> String {
        guard let start = text.range(of: signature) else {
            XCTFail("\(signature) not found", file: file, line: line)
            return ""
        }
        guard let open = text[start.upperBound...].firstIndex(of: "{") else { return "" }
        var depth = 0
        var i = open
        while i < text.endIndex {
            let c = text[i]
            if c == "{" { depth += 1 }
            if c == "}" {
                depth -= 1
                if depth == 0 { return String(text[start.lowerBound...i]) }
            }
            i = text.index(after: i)
        }
        return String(text[start.lowerBound...])
    }

    private func assertContains(_ haystack: String, _ needle: String, _ why: String,
                                file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertTrue(haystack.contains(needle), "\(why): expected to find `\(needle)`", file: file, line: line)
    }

    // MARK: (1) Move to Trash on a reopened, outdated report

    func testTrashRefusedWhenRunsAreNewerThanTheScan() throws {
        let app = try source("AppModel.swift")
        let reason = body(of: "var trashUnavailableReason: String?", in: app)
        assertContains(reason, "hasRunsSinceScan", "a run in History newer than the scan must disable Move to Trash")
    }

    func testTrashWaitsForHistoryOnAFreshlyOpenedReport() throws {
        let app = try source("AppModel.swift")
        let request = body(of: "func requestTrash(_ relpaths: [String])", in: app)
        assertContains(request, "historyState != .loaded", "Trash must not be offered before History has been read")
        assertContains(request, "loadHistory()", "Trash must read History first")
        let load = body(of: "func loadHistory()", in: app)
        assertContains(load, "continueTrashAfterHistory()", "the held-back Trash request must be looked at again once History has loaded")
    }

    func testTrashChecksEachItemAgainstTheScan() throws {
        let app = try source("AppModel.swift")
        let perform = body(of: "func performTrash(_ req: TrashRequest)", in: app)
        assertContains(perform, "changedSinceScan(", "each item's videos must be compared with the scan before trashItem")
        let check = body(of: "static func changedSinceScan(", in: app)
        assertContains(check, ".size", "the size is compared")
        assertContains(check, ".mtime", "the modification date is compared")
        assertContains(check, "modificationDate", "the date on disk is read")
        // The comparison must happen before the file is moved.
        let checkAt = try XCTUnwrap(perform.range(of: "changedSinceScan("))
        let trashAt = try XCTUnwrap(perform.range(of: "trashItem("))
        XCTAssertLessThan(checkAt.lowerBound, trashAt.lowerBound)
    }

    // MARK: (8) Closing intake after "Look Again" or a partly failed Add

    func testIntakeKeepsAChangedLibraryFlag() throws {
        let store = try source("IntakeStore.swift")
        assertContains(store, "private(set) var changedLibrary", "IntakeStore needs a changedLibrary flag")
        let apply = body(of: "func apply()", in: store)
        assertContains(apply, "noteLibraryChange(", "a finished or partly failed Add sets the flag")
        let undo = body(of: "func undoLastRun()", in: store)
        assertContains(undo, "noteLibraryChange(", "an undo sets the flag")
        // "Look Again" (scan) must not clear it.
        let scan = body(of: "func scan(noProbe: Bool = false)", in: store)
        XCTAssertFalse(scan.contains("changedLibrary = false"), "Look Again must not forget that the library changed")
    }

    func testCloseIntakeUsesTheFlagNotThePhase() throws {
        let app = try source("AppModel.swift")
        let close = body(of: "func closeIntake()", in: app)
        assertContains(close, "intake.changedLibrary", "closeIntake must look at changedLibrary")
        XCTAssertFalse(close.contains("phase == .finished"), "closeIntake must not depend on the phase any more")
        assertContains(close, "reportIsStale = true", "the report is marked out of date")
        assertContains(close, "historyChanged()", "History is marked out of date")
    }

    // MARK: (10) Intake and a job started from the menu bar

    func testIntakeRefusesWhileAnotherJobRuns() throws {
        let store = try source("IntakeStore.swift")
        assertContains(store, "var isBlocked: () -> Bool", "IntakeStore needs to know about AppModel's jobs")
        assertContains(body(of: "func scan(noProbe: Bool = false)", in: store), "refuseIfBlocked()", "scan refuses while blocked")
        assertContains(body(of: "func apply()", in: store), "refuseIfBlocked()", "Add refuses while blocked")
        assertContains(body(of: "var canScan: Bool", in: store), "isBlocked()", "Look Again is disabled while blocked")
        let app = try source("AppModel.swift")
        let open = body(of: "func openIntake()", in: app)
        assertContains(open, "isBlocked", "AppModel must hand the store its busy check")
        assertContains(open, "job != nil", "a running job blocks the sheet")
        assertContains(open, "tools.isMovingFiles", "a moving TV split blocks the sheet")
    }

    func testMenuCommandsAreOffWhileIntakeIsOpen() throws {
        let app = try source("AppModel.swift")
        assertContains(body(of: "func readiness(for kind: FixKind)", in: app), "intake != nil",
                       "the fix commands (all go through readiness) are off while the sheet is open")
        assertContains(body(of: "func startScan(", in: app), "intake == nil", "Scan Again refuses while the sheet is open")
        assertContains(body(of: "func performFix(_ kind: FixKind)", in: app), "intake == nil", "a fix refuses while the sheet is open")
        let menu = try source("MediaFixerApp.swift")
        let scanAgain = try XCTUnwrap(menu.range(of: "Button(\"Scan Again\")"))
        let line = menu[scanAgain.lowerBound...].prefix(260)
        XCTAssertTrue(line.contains("model.intake != nil"), "the Scan Again menu item is disabled while the sheet is open")
        let nfo = try source("NfoCommands.swift")
        assertContains(nfo, "model.intake != nil", "Write Info Files is disabled while the sheet is open")
        let nfoStore = try source("NfoStore.swift")
        assertContains(body(of: "func canWrite(_ model: AppModel)", in: nfoStore), "model.intake == nil",
                       "Write Info Files refuses while the sheet is open")
    }

    // MARK: (11) Orphaned python processes after quitting

    func testQuitStopsTheMissingEpisodesCheckAndHistory() throws {
        let app = try source("AppModel.swift")
        assertContains(app, "private var historyProcess: EngineProcess?", "the history run is kept so it can be stopped")
        assertContains(body(of: "func loadHistory()", in: app), "historyProcess = proc", "loadHistory remembers its process")
        let quit = body(of: "func stopForQuit()", in: app)
        assertContains(quit, "stopReadOnlyRunsForQuit()", "quitting stops the read-only runs")
        let stop = body(of: "private func stopReadOnlyRunsForQuit()", in: app)
        assertContains(stop, "TVFeatureStore.shared.cancelMissingCheck(waitUpTo:", "the missing-episodes check is stopped and waited for")
        assertContains(stop, "historyProcess", "the history run is stopped")
        let tv = try source("TVFeatureStore.swift")
        assertContains(body(of: "func cancelMissingCheck(", in: tv), "waitForExit", "cancelMissingCheck can wait for the process")
    }

    /// What stopForQuit relies on: terminate + waitForExit really ends a python child.
    func testTerminateAndWaitEndsTheProcess() throws {
        let sleep = URL(fileURLWithPath: "/bin/sleep")
        guard FileManager.default.isExecutableFile(atPath: sleep.path) else { throw XCTSkip("no /bin/sleep") }
        let log = FileManager.default.temporaryDirectory.appendingPathComponent("pf-quit-\(UUID().uuidString).log")
        defer { try? FileManager.default.removeItem(at: log) }
        let proc = EngineProcess(executable: sleep, arguments: ["30"], environment: [:], logURL: log,
                                 workingDirectory: FileManager.default.temporaryDirectory)
        try proc.start(queue: DispatchQueue(label: "pf-quit-test"), onEvent: { _ in }, onExit: { _ in })
        XCTAssertTrue(proc.isRunning)
        proc.interrupt(escalateAfter: 3)
        if !proc.waitForExit(timeout: 3) { proc.terminate(); proc.waitForExit(timeout: 2) }
        XCTAssertFalse(proc.isRunning, "nothing may be left running")
    }

    // MARK: (12) The outcome sheet and an earlier run's media-server status

    func testMediaServerStatusIsResetForEachRun() throws {
        let store = try source("MediaServerStore.swift")
        let begin = body(of: "func beginRun()", in: store)
        assertContains(begin, "resetRefresh()", "a new run forgets the refresh / trash / lastRefreshed status")
        let reset = body(of: "private func resetRefresh()", in: store)
        assertContains(reset, "generation += 1", "a reset drops answers still on their way")
        assertContains(reset, "lastRefreshed = nil", "Empty Trash in Plex is no longer offered")
        let refresh = body(of: "func refreshAfterFix(", in: store)
        assertContains(refresh, "guard mine == generation", "a superseded rescan answer is dropped")
        assertContains(body(of: "func emptyTrash()", in: store), "guard mine == generation", "a superseded trash answer is dropped")
        let app = try source("AppModel.swift")
        assertContains(body(of: "private func start(_ job: Job)", in: app), "mediaServer.beginRun()", "every job resets the status")
        let nfo = try source("NfoStore.swift")
        assertContains(body(of: "func perform(_ model: AppModel, target: MediaTarget)", in: nfo), "beginRun()",
                       "Write Info Files (its own job) resets the status too")
    }

    // MARK: (13) TV split apply / undo and History

    func testSplitRunsInvalidateHistory() throws {
        let app = try source("AppModel.swift")
        XCTAssertFalse(app.contains("private func historyChanged()"), "historyChanged must be callable from the stores")
        let tools = try source("LibraryToolsStore.swift")
        assertContains(body(of: "func applySplit()", in: tools), "historyChanged()", "a split apply invalidates History")
        assertContains(body(of: "func undoSplit()", in: tools), "historyChanged()", "a split undo invalidates History")
    }
}
