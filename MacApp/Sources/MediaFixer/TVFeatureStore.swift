import Foundation
import PlexFixerKit
import SwiftUI

/// TV-only state that is not part of AppModel: the approved "Need a look" items of the
/// loaded TV report, and the missing-episodes report (and its engine run).
///
/// One store for the app (`TVFeatureStore.shared`). Views call `sync(with:)` so it
/// follows the report that AppModel has loaded. Nothing here changes a library file:
/// the missing-episodes command only reads tv-plan.json and asks TVmaze.
@MainActor
@Observable
final class TVFeatureStore {
    static let shared = TVFeatureStore()

    /// The TV report folder this state belongs to.
    private(set) var reportDir: URL?
    private(set) var plan: TVPlan?
    @ObservationIgnored private var paths: EnginePaths?
    @ObservationIgnored private var home: URL?

    // MARK: Approvals

    /// Approval keys (episode ids / src paths) of "review" items the user approved.
    /// Saved per report, so they survive switching sections and reopening the report.
    private(set) var approvedIDs: Set<String> = []
    /// Approval keys of every "review" item in the loaded plan (what the engine's --approve can match).
    private(set) var reviewKeys: Set<String> = []

    // MARK: Missing episodes

    enum MissingState: Equatable {
        case idle                       // no report yet
        case running(done: Int, total: Int, message: String)
        case loaded
        case failed(String)
    }

    private(set) var missing: MissingEpisodesReport?
    private(set) var missingState: MissingState = .idle
    /// From the engine: exit 1 = TVmaze could not be reached (the report may still be there).
    private(set) var missingProblem: String?
    @ObservationIgnored private var process: EngineProcess?

    init() {}

    // MARK: Following the loaded report

    /// Point the store at AppModel's current TV report (cheap when nothing changed).
    func sync(with model: AppModel) {
        guard let report = model.report, report.type == .tv, let tv = report.tv else { return }
        attach(reportDir: report.reportDir, plan: tv.plan, paths: model.paths, home: model.home)
    }

    func attach(reportDir: URL, plan: TVPlan, paths: EnginePaths?, home: URL) {
        self.paths = paths
        self.home = home
        if self.reportDir?.standardizedFileURL == reportDir.standardizedFileURL { return }
        cancelMissingCheck()
        self.reportDir = reportDir
        self.plan = plan
        reviewKeys = Set(plan.reviewGroups.flatMap(\.items).map(\.approvalKey))
        approvedIDs = Self.loadApprovals(reportDir: reportDir, plan: plan)
        missing = nil
        missingProblem = nil
        missingState = .idle
        loadMissingReport()
    }

    /// The scan looked shows up online (better TVmaze matches).
    var scanWasOnline: Bool {
        if case .bool(let b)? = plan?.settings["online"] { return b }
        return false
    }

    // MARK: Approvals

    func isApproved(_ key: String) -> Bool { approvedIDs.contains(key) }

    func setApproved(_ key: String, _ on: Bool) {
        if on { approvedIDs.insert(key) } else { approvedIDs.remove(key) }
        saveApprovals()
    }

    func setApproved(_ keys: [String], _ on: Bool) {
        if on { approvedIDs.formUnion(keys) } else { approvedIDs.subtract(keys) }
        saveApprovals()
    }

    func binding(for key: String) -> Binding<Bool> {
        Binding(get: { self.isApproved(key) }, set: { self.setApproved(key, $0) })
    }

    /// Approved keys that are still "review" items of the loaded plan (sorted, for the engine).
    var approvedList: [String] {
        guard plan != nil else { return approvedIDs.sorted() }
        return approvedIDs.filter(reviewKeys.contains).sorted()
    }

    /// Writes the approvals of `reportDir` to `<home>/selections/<stamp> tv approve.json`
    /// for `EngineArgs.tvApply(..., approveFile:)`. nil when nothing is approved.
    func writeApproveFile(for reportDir: URL, home: URL) -> String? {
        let list: [String]
        if self.reportDir?.standardizedFileURL == reportDir.standardizedFileURL {
            list = approvedList
        } else {
            list = Self.loadApprovals(reportDir: reportDir, plan: nil).sorted()
        }
        return try? Selections.writeList(list, named: "tv approve",
                                         in: home.appendingPathComponent("selections"))?.path
    }

    static let approvalsFileName = "app-approved-review.json"

    private static func loadApprovals(reportDir: URL, plan: TVPlan?) -> Set<String> {
        let url = reportDir.appendingPathComponent(approvalsFileName)
        guard let data = try? Data(contentsOf: url),
              let list = try? JSONDecoder().decode([String].self, from: data) else { return [] }
        return Set(list)
    }

    private func saveApprovals() {
        guard let reportDir else { return }
        let url = reportDir.appendingPathComponent(Self.approvalsFileName)
        if approvedIDs.isEmpty {
            try? FileManager.default.removeItem(at: url)
            return
        }
        if let data = try? JSONSerialization.data(withJSONObject: approvedIDs.sorted(), options: [.prettyPrinted]) {
            try? data.write(to: url, options: .atomic)
        }
    }

    // MARK: Missing episodes

    var missingReportURL: URL? { reportDir.map(MissingEpisodesReport.url(inReport:)) }

    var isCheckingMissing: Bool {
        if case .running = missingState { return true }
        return false
    }

    /// Reads missing-episodes.json if an earlier check left one.
    func loadMissingReport() {
        guard let url = missingReportURL, FileManager.default.fileExists(atPath: url.path) else { return }
        do {
            missing = try MissingEpisodesReport.load(from: url)
            missingState = .loaded
        } catch {
            missingState = .failed("The missing-episodes report could not be read: \(error.localizedDescription)")
        }
    }

    /// Runs `plexfixer.episodes_missing` for the loaded report. It only reads tv-plan.json
    /// and asks TVmaze; it never touches the library.
    func checkMissingEpisodes(includeSpecials: Bool) {
        guard !isCheckingMissing, let reportDir else { return }
        guard let paths, let home else {
            missingState = .failed(String(localized: "Python was not found, so the episode lists cannot be checked."))
            return
        }
        let cache = EngineArgs.tvmazeCacheDir(home: home)
        try? FileManager.default.createDirectory(at: cache, withIntermediateDirectories: true)
        let args = EngineArgs.missingEpisodes(report: reportDir.path, cacheDir: cache.path, includeSpecials: includeSpecials)
        let log = home.appendingPathComponent("logs")
            .appendingPathComponent("\(DateParsing.folderStamp()) missing episodes.log")
        let proc = EngineProcess(executable: paths.python, arguments: args,
                                 environment: EngineLocator.environment(engineDir: paths.engineDir, home: home),
                                 logURL: log, workingDirectory: home)
        process = proc
        missingProblem = nil
        missingState = .running(done: 0, total: 0, message: String(localized: "Checking the episode lists on TVmaze"))
        let forReport = reportDir
        do {
            try proc.start(onEvent: { [weak self] ev in
                MainActor.assumeIsolated { self?.handle(ev, for: forReport) }
            }, onExit: { [weak self] exit in
                MainActor.assumeIsolated { self?.finished(exit, for: forReport) }
            })
        } catch {
            process = nil
            missingState = .failed("Python could not be started: \(error.localizedDescription)")
        }
    }

    /// Stops a running check. With `waitUpTo` (for quitting) it also waits that long for
    /// the python process to end, and ends it hard (SIGTERM) if it has not: the check only
    /// reads, so nothing is lost, and nothing is left running after the app has gone.
    func cancelMissingCheck(waitUpTo seconds: TimeInterval? = nil) {
        let proc = process
        proc?.interrupt(escalateAfter: 3)
        process = nil
        if isCheckingMissing { missingState = missing == nil ? .idle : .loaded }
        if let seconds, let proc {
            if !proc.waitForExit(timeout: seconds) {
                proc.terminate()
                proc.waitForExit(timeout: 1)
            }
        }
    }

    private func handle(_ ev: EngineEvent, for dir: URL) {
        guard dir == reportDir, isCheckingMissing else { return }
        switch ev {
        case .progress(_, let done, let total, let message):
            missingState = .running(done: done, total: total, message: message ?? String(localized: "Checking the episode lists on TVmaze"))
        case .phase(_, let message):
            missingState = .running(done: 0, total: 0, message: message ?? String(localized: "Checking the episode lists on TVmaze"))
        default:
            break
        }
    }

    private func finished(_ exit: EngineExit, for dir: URL) {
        guard dir == reportDir else { return }
        process = nil
        if exit.interrupted {
            missingState = missing == nil ? .idle : .loaded
            return
        }
        // Exit 1 = TVmaze could not be reached; the report is still written, so show it.
        if !exit.succeeded {
            missingProblem = exit.errorMessage ?? String(localized: "TVmaze could not be reached (code \(String(exit.code))).")
        }
        loadMissingReport()
        if missing == nil {
            missingState = .failed(missingProblem ?? String(localized: "The check did not finish (code \(String(exit.code)))."))
        } else {
            missingState = .loaded
        }
    }
}
