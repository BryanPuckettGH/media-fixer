import AppKit
import Foundation
import PlexFixerKit
import SwiftUI

/// State and engine runs for the library tools:
/// - Library Stats (`plexfixer.insights`, read-only, well under a second),
/// - Check for Damaged Videos (`plexfixer.health`, read-only, runs ffmpeg),
/// - Move TV shows out of the Movies folder (`plexfixer.split`, moves folders, undoable).
///
/// Runs the engine the same way AppModel does (EngineProcess with the engine's
/// environment and a log in <home>/logs), but keeps its own processes, so the
/// main window never switches to the progress screen for these tools.
/// Swift never moves or deletes a library file itself: the split goes through the engine.
@MainActor
@Observable
final class LibraryToolsStore {
    /// Where paths, the data folder, the loaded report and toasts come from. Set by AppModel.
    @ObservationIgnored weak var model: AppModel?

    init(model: AppModel? = nil) {
        self.model = model
        // Never leave a check (and its ffmpeg runs) behind when the app quits.
        quitObserver = NotificationCenter.default.addObserver(forName: NSApplication.willTerminateNotification,
                                                              object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.stopAll() }
        }
    }

    @ObservationIgnored private var quitObserver: NSObjectProtocol?

    func attach(_ model: AppModel) { self.model = model }

    enum Phase: Equatable {
        case idle
        case running(done: Int, total: Int, message: String?)
        case stopping
        case failed(String)

        var isRunning: Bool {
            switch self {
            case .running, .stopping: return true
            default: return false
            }
        }
    }

    // MARK: - Insights (Library Stats)

    var insights: LibraryInsights?
    /// The report folder `insights` belongs to.
    var insightsReportDir: URL?
    var insightsPhase: Phase = .idle

    /// Insights for this report: reads insights.json when it is newer than plan.json, else
    /// runs `plexfixer.insights`. Cheap to call often (does nothing when already loaded).
    func ensureInsights(reportDir: URL) {
        if insightsReportDir == reportDir && (insights != nil || insightsPhase.isRunning) { return }
        refreshInsights(reportDir: reportDir, force: false)
    }

    /// AppModel calls this after every successful movie scan (force: the plan is new).
    func refreshInsights(reportDir: URL, force: Bool = true) {
        let planURL = reportDir.appendingPathComponent("plan.json")
        let file = reportDir.appendingPathComponent(LibraryInsights.fileName)
        if insightsReportDir != reportDir { insights = nil }
        insightsReportDir = reportDir
        guard FileManager.default.fileExists(atPath: planURL.path) else {
            insights = nil
            insightsPhase = .failed(String(localized: "Stats are only made for movie libraries."))
            return
        }
        if !force, Self.isFresh(file, comparedTo: planURL), let loaded = try? LibraryInsights.load(from: file) {
            insights = loaded
            insightsPhase = .idle
            return
        }
        insightsPhase = .running(done: 0, total: 0, message: String(localized: "Working out your library stats"))
        Task {
            let exit = await run(EngineArgs.insights(report: reportDir.path), label: "insights", slot: .insights) { _ in }
            guard self.insightsReportDir == reportDir else { return }
            if exit.succeeded, let loaded = try? LibraryInsights.load(from: file) {
                self.insights = loaded
                self.insightsPhase = .idle
            } else if let loaded = try? LibraryInsights.load(from: file) {   // an older file is better than nothing
                self.insights = loaded
                self.insightsPhase = .idle
            } else {
                self.insightsPhase = .failed(exit.errorMessage ?? String(localized: "The library stats could not be worked out."))
            }
        }
    }

    static func isFresh(_ file: URL, comparedTo plan: URL) -> Bool {
        let fm = FileManager.default
        guard let a = (try? fm.attributesOfItem(atPath: file.path))?[.modificationDate] as? Date else { return false }
        guard let b = (try? fm.attributesOfItem(atPath: plan.path))?[.modificationDate] as? Date else { return true }
        return a >= b
    }

    // MARK: - Health (Check for Damaged Videos)

    var health: HealthReport?
    var healthReportDir: URL?
    var healthPhase: Phase = .idle
    /// The "ffmpeg is needed" explanation sheet.
    var showFFmpegHelp = false

    /// ffmpeg next to the ffprobe in use, else Homebrew's (the app bundles only ffprobe).
    var ffmpegPath: String? { FFmpegLocator.find(nearFFprobe: model?.ffprobePath) }

    /// Shows the results of an earlier check of this report, if there is one.
    func loadSavedHealth(reportDir: URL) {
        guard healthReportDir != reportDir || health == nil, !healthPhase.isRunning else { return }
        healthReportDir = reportDir
        health = try? HealthReport.load(from: reportDir.appendingPathComponent(HealthReport.fileName))
    }

    func startHealthCheck(reportDir: URL) {
        guard !healthPhase.isRunning else { return }
        guard let model, !model.readOnly else { model?.toast = String(localized: "Checking is switched off in this test mode."); return }
        guard let ffmpeg = ffmpegPath else { showFFmpegHelp = true; return }
        healthReportDir = reportDir
        healthPhase = .running(done: 0, total: 0, message: String(localized: "Finding the videos to check"))
        let args = EngineArgs.healthCheck(report: reportDir.path, ffmpeg: ffmpeg)
        Task {
            let exit = await run(args, label: "health", slot: .health) { ev in
                guard case .running = self.healthPhase else { return }
                switch ev {
                case .progress(_, let done, let total, let message):
                    self.healthPhase = .running(done: done, total: total, message: message)
                case .phase(_, let message):
                    if case .running(let d, let t, _) = self.healthPhase { self.healthPhase = .running(done: d, total: t, message: message) }
                default: break
                }
            }
            // health.json is saved even when the check was stopped part way.
            let saved = try? HealthReport.load(from: reportDir.appendingPathComponent(HealthReport.fileName))
            if self.healthReportDir == reportDir, let saved { self.health = saved }
            if exit.code == 3 {
                self.healthPhase = .idle
                self.showFFmpegHelp = true
            } else if exit.succeeded || exit.interrupted {
                self.healthPhase = .idle
                if exit.interrupted { self.model?.toast = String(localized: "The check was stopped. What was checked so far is shown.") }
            } else {
                self.healthPhase = .failed(exit.errorMessage ?? String(localized: "The check did not finish."))
            }
        }
    }

    /// Stop sends SIGTERM: the engine kills every running ffmpeg, then saves what it has.
    func stopHealthCheck() {
        guard healthPhase.isRunning else { return }
        healthPhase = .stopping
        processes[.health]?.terminate()
    }

    // MARK: - Split (move TV shows out of the Movies folder)

    enum SplitPhase: Equatable {
        case choosing, scanning, preview, applying, done, undoing, undone
        case failed(String)
    }

    struct SplitOutcome: Equatable {
        var moved = 0
        var skipped = 0
        var failed = 0
        var bytes: Int64 = 0
        var runDir: String?
        var putBack = 0
        var problems = 0
    }

    var splitSheetShown = false
    var splitPhase: SplitPhase = .choosing
    var splitMovies: String = ""
    var splitTVFolder: URL?
    var splitPlan: SplitPlan?
    var splitReportDir: URL?
    var splitSelection = SplitSelection()
    var splitOutcome = SplitOutcome()
    var splitProgress: String?
    /// Bumped by every split scan, so a scan that was stopped cannot overwrite a newer one.
    @ObservationIgnored private var splitGeneration = 0

    /// How many movies of this scan the engine left alone because they look like TV.
    static func tvItemCount(_ index: LibraryIndex) -> Int {
        index.plan.layout.filter { $0.notes.contains { $0.hasPrefix("looks like a TV episode") } }.count
    }

    /// Opens the split sheet for the loaded movie library.
    func openSplit() {
        guard let root = model?.report?.root, !root.isEmpty else { return }
        openSplit(movies: root)
    }

    func openSplit(movies: String) {
        if splitPhase == .applying || splitPhase == .undoing || splitPhase == .scanning {
            splitSheetShown = true
            return
        }
        splitMovies = movies
        splitPlan = nil
        splitReportDir = nil
        splitSelection = SplitSelection()
        splitOutcome = SplitOutcome()
        splitProgress = nil
        splitTVFolder = Self.suggestedTVFolder(movies: movies)
        splitPhase = .choosing
        splitSheetShown = true
    }

    /// "TV Shows" (or "TV") next to the movie folder, when it is there.
    static func suggestedTVFolder(movies: String) -> URL? {
        let parent = URL(fileURLWithPath: movies).deletingLastPathComponent()
        for name in ["TV Shows", "TV", "Shows", "TV Series"] {
            let u = parent.appendingPathComponent(name)
            var isDir: ObjCBool = false
            if FileManager.default.fileExists(atPath: u.path, isDirectory: &isDir), isDir.boolValue { return u }
        }
        return nil
    }

    func chooseTVFolder() {
        let panel = NSOpenPanel()
        panel.title = String(localized: "Choose your TV folder")
        panel.message = String(localized: "Pick the folder your TV library uses. It has to be on the same drive as your movies.")
        panel.prompt = String(localized: "Choose")
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        panel.directoryURL = splitTVFolder ?? URL(fileURLWithPath: splitMovies).deletingLastPathComponent()
        if panel.runModal() == .OK, let url = panel.url {
            splitTVFolder = url
            if splitPhase != .choosing { splitPhase = .choosing; splitPlan = nil }
        }
    }

    /// Same drive as the movie folder (the engine checks again: moves are renames).
    static func sameVolume(_ a: String, _ b: URL) -> Bool {
        func dev(_ path: String) -> dev_t? {
            var p = path
            while !p.isEmpty {
                var st = stat()
                if stat(p, &st) == 0 { return st.st_dev }
                let parent = (p as NSString).deletingLastPathComponent
                if parent == p { break }
                p = parent
            }
            return nil
        }
        guard let x = dev(a), let y = dev(b.path) else { return false }
        return x == y
    }

    func scanSplit() {
        guard let model, let tv = splitTVFolder, !splitMovies.isEmpty else { return }
        guard !model.readOnly else { model.toast = String(localized: "This is switched off in this test mode."); return }
        guard Self.sameVolume(splitMovies, tv) else {
            splitPhase = .failed(String(localized: "The TV folder is on a different drive from your movies. Shows are moved instantly (renamed, never copied), so the TV folder has to be on the same drive."))
            return
        }
        let out = EngineArgs.splitReportDir(home: model.home)
        guard processes[.split] == nil else { model.toast = String(localized: "Please wait until the last step has stopped."); return }
        splitPhase = .scanning
        splitProgress = String(localized: "Looking for TV shows")
        splitGeneration += 1
        let generation = splitGeneration
        let args = EngineArgs.splitScan(movies: splitMovies, tvDest: tv.path, out: out.path)
        Task {
            let exit = await run(args, label: "split scan", slot: .split) { ev in
                guard self.splitGeneration == generation, self.splitPhase == .scanning else { return }
                if case .progress(_, let d, let t, let m) = ev, t > 0 { self.splitProgress = String(localized: "\(m ?? String(localized: "Looking")) (\(String(d)) of \(String(t)))") }
            }
            guard self.splitGeneration == generation, self.splitPhase == .scanning else { return }
            let dir = exit.done?.reportDir.map { URL(fileURLWithPath: $0) } ?? out
            if exit.succeeded, let plan = try? SplitPlan.load(from: dir.appendingPathComponent(SplitPlan.fileName)) {
                self.splitPlan = plan
                self.splitReportDir = dir
                self.splitSelection = SplitSelection()
                self.splitPhase = .preview
            } else if exit.interrupted {
                self.splitPhase = .choosing
            } else {
                self.splitPhase = .failed(exit.errorMessage ?? String(localized: "Media Fixer could not look through the movie folder."))
            }
        }
    }

    var splitMovingItems: [SplitItem] { splitPlan.map { splitSelection.moving($0) } ?? [] }

    func applySplit() {
        guard let model, let plan = splitPlan, let dir = splitReportDir, splitPhase == .preview else { return }
        guard !model.readOnly else { model.toast = String(localized: "This is switched off in this test mode."); return }
        guard !model.isBusy else { model.toast = String(localized: "Please wait until the current job is done."); return }
        guard !splitMovingItems.isEmpty else { return }
        let lists = model.home.appendingPathComponent("selections")
        let exclude = try? Selections.writeList(splitSelection.excludeList(plan), named: "split exclude", in: lists)
        let include = try? Selections.writeList(splitSelection.includeList(plan), named: "split include", in: lists)
        splitPhase = .applying
        splitProgress = String(localized: "Moving TV shows to \(splitTVFolder?.lastPathComponent ?? String(localized: "the TV folder"))")
        let args = EngineArgs.splitApply(report: dir.path, yes: true, excludeFile: exclude?.path, includeFile: include?.path)
        Task {
            let exit = await run(args, label: "split apply", slot: .split) { ev in
                if case .progress(_, let d, let t, _) = ev, t > 0 { self.splitProgress = String(localized: "Moved \(String(d)) of \(String(t))") }
            }
            let s = exit.done?.summary ?? [:]
            self.splitOutcome = SplitOutcome(moved: s["moved"]?.int ?? 0, skipped: s["skipped"]?.int ?? 0,
                                              failed: s["failed"]?.int ?? 0, bytes: s["bytes"]?.int64 ?? 0,
                                              runDir: exit.done?.runDir)
            // Anything moved (or a finished run with a run folder): the report and History are out of date.
            if exit.done != nil || self.splitOutcome.moved > 0 {
                if self.splitOutcome.moved > 0 { self.model?.reportIsStale = true }
                self.model?.historyChanged()
            }
            if exit.done != nil && (exit.succeeded || self.splitOutcome.moved > 0) {
                self.splitPhase = .done
            } else {
                self.splitPhase = .failed(exit.errorMessage ?? String(localized: "The TV shows could not be moved. Nothing was deleted."))
            }
        }
    }

    /// Puts the last split run back (the History page can undo it later too).
    func undoSplit() {
        guard let model, let runDir = splitOutcome.runDir, splitPhase == .done else { return }
        guard !model.isBusy else { model.toast = String(localized: "Please wait until the current job is done."); return }
        splitPhase = .undoing
        splitProgress = String(localized: "Putting the TV shows back")
        Task {
            let exit = await run(EngineArgs.splitUndo(runDir: runDir), label: "split undo", slot: .split) { _ in }
            let s = exit.done?.summary ?? [:]
            self.splitOutcome.putBack = s["put_back"]?.int ?? 0
            self.splitOutcome.problems = s["problems"]?.int ?? 0
            self.model?.reportIsStale = true
            if exit.done != nil || self.splitOutcome.putBack > 0 { self.model?.historyChanged() }
            self.splitPhase = exit.succeeded ? .undone : .failed(exit.errorMessage ?? String(localized: "Some items could not be put back. See the log."))
        }
    }

    /// Scan the TV folder the shows went to (as a TV library).
    func scanTVDestination() {
        guard let tv = splitTVFolder else { return }
        splitSheetShown = false
        model?.startScan(folder: tv.path, type: .tv)
    }

    /// Stops a split scan (safe); a running apply stops between two moves (SIGINT) and keeps its undo list.
    func cancelSplit() {
        switch splitPhase {
        case .scanning:
            processes[.split]?.terminate()
            splitPhase = .choosing
        case .applying, .undoing:
            processes[.split]?.interrupt()
        default:
            splitSheetShown = false
        }
    }

    // MARK: - Running the engine

    enum Slot: Hashable { case insights, health, split }
    @ObservationIgnored private var processes: [Slot: EngineProcess] = [:]

    var isBusy: Bool { healthPhase.isRunning || [.scanning, .applying, .undoing].contains(splitPhase) }
    /// True while the split is moving files (quitting must wait).
    var isMovingFiles: Bool { splitPhase == .applying || splitPhase == .undoing }

    /// For quitting: stops the check (SIGTERM, which also stops its ffmpeg runs) and a split scan;
    /// a split apply/undo is asked to stop between two moves. Waits up to `timeout` seconds.
    func stopAll(timeout: TimeInterval = 4) {
        if let p = processes[.health] { p.terminate() }
        if let p = processes[.insights] { p.terminate() }
        if splitPhase == .scanning { processes[.split]?.terminate() } else { processes[.split]?.interrupt() }
        for p in processes.values { _ = p.waitForExit(timeout: timeout) }
    }

    private func run(_ args: [String], label: String, slot: Slot,
                     onEvent: @escaping @MainActor (EngineEvent) -> Void) async -> EngineExit {
        guard let model, let paths = model.paths else {
            return EngineExit(status: -1, errorMessage: model?.setupProblem?.errorDescription ?? String(localized: "Media Fixer is not ready yet."))
        }
        let log = model.home.appendingPathComponent("logs").appendingPathComponent("\(DateParsing.folderStamp()) \(label).log")
        let proc = EngineProcess(executable: paths.python, arguments: args,
                                 environment: EngineLocator.environment(engineDir: paths.engineDir, home: model.home,
                                                                        base: model.environment),
                                 logURL: log, workingDirectory: model.home)
        processes[slot] = proc
        let exit = await withCheckedContinuation { (cont: CheckedContinuation<EngineExit, Never>) in
            do {
                try proc.start(onEvent: { ev in MainActor.assumeIsolated { onEvent(ev) } },
                               onExit: { exit in cont.resume(returning: exit) })
            } catch {
                cont.resume(returning: EngineExit(status: -1, errorMessage: "Python could not be started: \(error.localizedDescription)",
                                                  logURL: proc.logURL))
            }
        }
        if processes[slot] === proc { processes[slot] = nil }
        return exit
    }

    // MARK: - Files

    /// Reveals a path relative to `root` in Finder.
    func reveal(_ relpath: String, root: String) {
        guard let model, !model.readOnly else { return }
        let url = URL(fileURLWithPath: root).appendingPathComponent(relpath)
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else {
            model.toast = String(localized: "That file is not there any more.")
        }
    }

    /// "Re-download this one": copies a clean name to search for and says what to do next.
    /// Nothing is downloaded or removed by Media Fixer.
    func copyForRedownload(relpath: String) {
        let name = searchName(relpath: relpath)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(name, forType: .string)
        model?.toast = String(localized: "Copied “\(name)”. Paste it into your download app to get a fresh copy; the damaged file stays until you remove it.")
    }

    func searchName(relpath: String) -> String {
        if let index = model?.report?.movies, index.unitsById[relpath] != nil || index.plan.identities[relpath] != nil {
            return index.displayTitle(unitId: relpath)
        }
        return ((relpath as NSString).lastPathComponent as NSString).deletingPathExtension
    }
}
