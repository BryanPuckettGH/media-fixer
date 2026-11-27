import AppKit
import Foundation
import PlexFixerKit
import SwiftUI
@preconcurrency import UserNotifications

/// Everything the window shows, and every engine run.
/// Swift never moves, renames or deletes a library file itself: all changes
/// go through the engine (apply / tidy / undo).
@MainActor
@Observable
final class AppModel {
    enum Screen: Equatable { case welcome, working, results, success }

    // Where things are
    let home: URL
    let environment = ProcessInfo.processInfo.environment
    var paths: EnginePaths?
    var setupProblem: LocatorError?
    var engineDirMissing = false
    var ffprobePath: String?
    var checkingSetup = true

    /// Debug/test switch: never run anything that touches a library.
    let readOnly: Bool

    // Navigation
    var screen: Screen = .welcome
    var section: ResultSection = .overview
    var search = ""

    // The chosen library (Welcome screen)
    var chosenFolder: URL?
    var chosenType: LibraryType = .movies
    var suggestedType: LibraryType?

    // The loaded report
    var report: LoadedReport?
    var loadingReport = false
    var reportIsStale = false          // a fix ran after this scan
    var selections = Selections()
    var finalSummary: [String] = []    // success screen

    // Work in progress
    var job: Job?
    var activeSheet: ActiveSheet?
    var alert: AlertInfo?
    var toast: String?
    /// File actions (selection, Quick Look, Trash)
    var selectedPaths: [String] = []
    var quickLookURL: URL?
    var pendingTrash: TrashRequest?
    var trashed: Set<String> = []

    // History
    var history: [HistoryRun] = []
    enum HistoryState: Equatable { case idle, loading, loaded, failed(String) }
    var historyState: HistoryState = .idle

    var recents: [RecentLibrary] = []
    private var activity: NSObjectProtocol?
    /// Set by the window so non-view code can open other windows (About).
    @ObservationIgnored var openWindowAction: ((String) -> Void)?

    init() {
        let env = ProcessInfo.processInfo.environment
        home = EngineLocator.homeDirectory(environment: env)
        readOnly = env["PLEXFIXER_APP_READONLY"] == "1"
        EngineLocator.prepareHome(home)
        loadRecents()
        Task { await checkSetup() }
    }

    // MARK: - Setup

    func checkSetup() async {
        checkingSetup = true
        let userPython = UserDefaults.standard.string(forKey: SettingsKey.pythonPath)
        let userFFprobe = UserDefaults.standard.string(forKey: SettingsKey.ffprobePath)
        let env = environment
        let homeURL = home
        let found = await Task.detached { () -> (URL?, Result<(URL, String), LocatorError>, String?) in
            (EngineLocator.engineDirectory(environment: env),
             EngineLocator.findPython(userPath: userPython),
             EngineLocator.findFFprobe(userPath: userFFprobe))
        }.value
        ffprobePath = found.2
        engineDirMissing = found.0 == nil
        switch (found.0, found.1) {
        case (let dir?, .success(let (py, version))):
            paths = EnginePaths(engineDir: dir, python: py, pythonVersion: version, home: homeURL)
            setupProblem = nil
        case (nil, _):
            paths = nil
            setupProblem = .engineNotFound
        case (_, .failure(let err)):
            paths = nil
            setupProblem = err
        }
        checkingSetup = false
        // Friend-ready first run: show what is missing (once for the optional ffprobe).
        let probeWanted = UserDefaults.standard.object(forKey: SettingsKey.useProbe) as? Bool ?? true
        let ffprobeAsked = UserDefaults.standard.bool(forKey: "setup.ffprobeAsked")
        if activeSheet == nil && job == nil && screen == .welcome
            && (paths == nil || (ffprobePath == nil && probeWanted && !ffprobeAsked)) {
            activeSheet = .setup
        }
        presentPendingSheets()
    }

    /// The first-launch "How do you watch…" picker comes after the setup sheet, never instead of it.
    func presentPendingSheets() {
        guard activeSheet == nil, job == nil, !checkingSetup else { return }
        if !UserDefaults.standard.bool(forKey: "targetChosen") { activeSheet = .targetPicker }
    }

    var isBusy: Bool { job != nil }

    // MARK: - Choosing a library

    func chooseFolder() {
        let panel = NSOpenPanel()
        panel.title = "Choose your library folder"
        panel.message = "Pick the folder that holds all your movie (or TV show) folders."
        panel.prompt = "Choose"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url { setChosenFolder(url) }
    }

    func setChosenFolder(_ url: URL, type: LibraryType? = nil) {
        chosenFolder = url
        if let type { chosenType = type }
        screen = .welcome
        suggestedType = nil
        let folder = url
        Task {
            let guess = await Task.detached { LibraryGuess.guessType(folder) }.value
            guard self.chosenFolder == folder else { return }
            if let recent = self.recents.first(where: { $0.path == folder.path }) {
                self.chosenType = recent.type
            } else if type == nil {
                self.chosenType = guess
            }
            self.suggestedType = guess
        }
    }

    func openPreviousReport() {
        let panel = NSOpenPanel()
        panel.title = "Open a previous report"
        panel.message = "Pick a report folder (it has plan.json or tv-plan.json in it)."
        panel.prompt = "Open"
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowedContentTypes = [.json, .folder]
        panel.directoryURL = home.appendingPathComponent("reports")
        if panel.runModal() == .OK, let url = panel.url {
            Task { await openReport(at: url) }
        }
    }

    /// Opens a report folder (or a plan.json / tv-plan.json file) without scanning.
    @discardableResult
    func openReport(at url: URL, keepSelections: Bool = false) async -> Bool {
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir) else {
            alert = AlertInfo(title: "That report was not found", message: url.path)
            return false
        }
        let folder = isDir.boolValue ? url : url.deletingLastPathComponent()
        let candidates: [(URL, LibraryType)] = isDir.boolValue
            ? [(folder.appendingPathComponent("plan.json"), .movies), (folder.appendingPathComponent("tv-plan.json"), .tv)]
            : [(url, url.lastPathComponent.hasPrefix("tv-") ? .tv : .movies)]
        guard let (planURL, type) = candidates.first(where: { FileManager.default.fileExists(atPath: $0.0.path) }) else {
            alert = AlertInfo(title: "No report in that folder",
                              message: "A report folder has a file called plan.json (movies) or tv-plan.json (TV shows) in it.")
            return false
        }
        loadingReport = true
        defer { loadingReport = false }
        do {
            let loaded: LoadedReport = try await Task.detached(priority: .userInitiated) {
                switch type {
                case .movies: return LoadedReport(reportDir: folder, planURL: planURL, movies: try LibraryIndex.load(planURL: planURL))
                case .tv: return LoadedReport(reportDir: folder, planURL: planURL, tv: try TVIndex.load(planURL: planURL))
                }
            }.value
            if !keepSelections { selections = Selections() }
            trashed = []; selectedPaths = []
            report = loaded
            reportIsStale = false
            history = []
            historyState = .idle
            search = ""
            if !ResultSection.sections(for: loaded.type).contains(section) { section = .overview }
            // While a job runs (a scan inside Fix Everything) the progress screen stays up.
            if job == nil { screen = .results }
            if !loaded.root.isEmpty {
                remember(RecentLibrary(path: loaded.root, type: loaded.type, lastScan: loaded.createdAt, lastReport: folder.path))
            }
            return true
        } catch {
            alert = AlertInfo(title: "The report could not be read",
                              message: "\(planURL.lastPathComponent) in \(folder.path) is damaged or not a Media Fixer report.\n\n\(error.localizedDescription)")
            return false
        }
    }

    // MARK: - Scanning

    /// Starts a scan of the chosen folder (Welcome screen) or of the loaded library.
    func startScan(folder: String? = nil, type: LibraryType? = nil, noProbe: Bool = false) {
        let library = folder ?? chosenFolder?.path ?? report?.root
        let libType = type ?? (folder == nil && chosenFolder == nil ? report?.type : nil) ?? chosenType
        guard let library, !library.isEmpty else { chooseFolder(); return }
        guard !readOnly else { toast = "Scanning is switched off in this test mode."; return }
        guard preflightOK() else { return }
        let options = ScanOptions(defaults: .standard)
        if options.useProbe && !noProbe && ffprobePath == nil {
            activeSheet = .ffprobeMissing(library: library, type: libType)
            return
        }
        let job = Job(kind: .scan, title: "Scanning \((library as NSString).lastPathComponent)", steps: [])
        Task {
            let ok = await runScan(library: library, type: libType, noProbe: noProbe, job: job, standalone: true)
            if ok { self.notify("Scan finished", "\((library as NSString).lastPathComponent) is ready to review.") }
        }
    }

    /// Runs one scan as (part of) a job and loads its report. Returns true when the new report is loaded.
    @discardableResult
    private func runScan(library: String, type: LibraryType, noProbe: Bool, job: Job, standalone: Bool,
                         keepSelections: Bool = false) async -> Bool {
        let options = ScanOptions(defaults: .standard)
        let stamp = DateParsing.folderStamp()
        var outDir = home.appendingPathComponent("reports").appendingPathComponent(type == .tv ? "\(stamp) tv" : stamp)
        var n = 2
        while FileManager.default.fileExists(atPath: outDir.path) {
            outDir = home.appendingPathComponent("reports").appendingPathComponent(type == .tv ? "\(stamp)_\(n) tv" : "\(stamp)_\(n)")
            n += 1
        }
        let args = EngineArgs.scan(type: type, library: library, out: outDir.path, options: options,
                                   ffprobe: ffprobePath, noProbe: noProbe)
        if standalone { start(job) }
        let exit = await run(args, label: "scan", job: job)
        if exit.succeeded {
            let planPath = exit.done?.plan
                ?? outDir.appendingPathComponent(type == .tv ? "tv-plan.json" : "plan.json").path
            let reportDir = exit.done?.reportDir.map { URL(fileURLWithPath: $0) } ?? outDir
            let target = FileManager.default.fileExists(atPath: planPath) ? URL(fileURLWithPath: planPath) : reportDir
            let ok = await openReport(at: target, keepSelections: keepSelections)
            if standalone { finishJob() }
            return ok
        }
        if standalone { finishJob() }
        if exit.ffprobeMissing {
            activeSheet = .ffprobeMissing(library: library, type: type)
        } else if exit.interrupted {
            toast = "The scan was stopped. Nothing in your library was changed."
        } else {
            showFailure(title: "The scan did not finish", exit: exit,
                        fallback: "Nothing in your library was changed.")
        }
        return false
    }

    // MARK: - Fixing

    enum FixReadiness: Equatable { case ok, noReport, readOnly, unreachable, busy, nothing }

    func readiness(for kind: FixKind) -> FixReadiness {
        guard let report else { return .noReport }
        if readOnly { return .readOnly }
        if isBusy { return .busy }
        if !report.libraryReachable { return .unreachable }
        if let m = report.movies {
            switch kind {
            case .duplicates: return duplicateCopiesToRemove(m) > 0 ? .ok : .nothing
            case .cleanup: return cleanupRowsToMove(m).count > 0 ? .ok : .nothing
            case .artwork: return m.missingArt.isEmpty ? .nothing : .ok
            case .tidy: return m.layout.contains { $0.willRename && !selections.leaveAlone.contains($0.id) } ? .ok : .nothing
            case .fixAll: return .ok
            }
        }
        if let t = report.tv {
            return (t.renameCount + t.holdCount) > 0 ? .ok : .nothing
        }
        return .noReport
    }

    func readinessHelp(_ r: FixReadiness) -> String {
        switch r {
        case .ok: return ""
        case .noReport: return "Scan a library first."
        case .readOnly: return "Fixing is switched off in this test mode."
        case .unreachable: return "The library folder can't be found right now. Is the drive connected?"
        case .busy: return "Media Fixer is busy. Wait for it to finish."
        case .nothing: return "There is nothing to do here."
        }
    }

    func duplicateCopiesToRemove(_ m: LibraryIndex) -> Int {
        m.duplicates.flatMap(\.copies).filter { $0.removable && !selections.keptCopies.contains($0.id) }.count
    }

    /// Junk, sample and leftover items that Clean Up would move (not duplicates).
    func cleanupRowsToMove(_ m: LibraryIndex) -> [CleanupRow] {
        m.cleanupGroups.flatMap(\.rows).filter {
            $0.engineWillMove && !selections.skippedCleanup.contains($0.src)
                && ["junk", "sample", "leftover"].contains($0.category)
        }
    }

    func excludedAutomaticCount(_ m: LibraryIndex) -> Int {
        var n = 0
        for d in m.duplicates { for c in d.copies where c.removable && selections.keptCopies.contains(c.id) { n += 1 } }
        for g in m.cleanupGroups { for r in g.rows where r.engineWillMove && selections.skippedCleanup.contains(r.src) { n += 1 } }
        return n
    }

    func requestFix(_ kind: FixKind) {
        if report?.type == .tv && kind != .fixAll { toast = "For TV shows, use Fix Everything."; return }
        if kind == .artwork && !report!.libraryReachable { toast = readinessHelp(.unreachable); return }
        let r = readiness(for: kind)
        guard r == .ok else {
            toast = readinessHelp(r)
            return
        }
        activeSheet = .confirm(kind)
    }

    private func writeSelectionFile(_ list: [String], name: String) -> String? {
        do {
            return try Selections.writeList(list, named: name, in: home.appendingPathComponent("selections"))?.path
        } catch {
            alert = AlertInfo(title: "Your choices could not be saved", message: error.localizedDescription)
            return nil
        }
    }

    /// Runs the engine without --yes and shows what it would do.
    func showPreview(_ kind: FixKind) {
        guard let report, let paths, !isBusy, !readOnly else { return }
        _ = paths
        let job = Job(kind: .preview, title: "Working out exactly what will happen", steps: [])
        let args: [String]
        switch (report.type, kind) {
        case (.tv, _):
            args = EngineArgs.apply(type: .tv, report: report.reportDir.path, yes: false,
                                    excludeFile: writeSelectionFile(selections.excludeList + selections.leaveAloneList, name: "tv exclude"))
        case (.movies, .tidy):
            args = EngineArgs.tidy(report: report.reportDir.path, yes: false,
                                   leaveAloneFile: writeSelectionFile(selections.leaveAloneList, name: "leave alone"))
        case (.movies, .artwork):
            args = EngineArgs.artworkFetch(report: report.reportDir.path, yes: false)
        case (.movies, .duplicates):
            args = EngineArgs.apply(report: report.reportDir.path, yes: false,
                                    excludeFile: writeSelectionFile(selections.excludeList, name: "exclude"), only: ["duplicate"])
        case (.movies, .cleanup):
            args = EngineArgs.apply(report: report.reportDir.path, yes: false,
                                    excludeFile: writeSelectionFile(selections.excludeList, name: "exclude"),
                                    only: ["junk", "sample", "leftover"])
        case (.movies, _):
            args = EngineArgs.apply(report: report.reportDir.path, yes: false,
                                    excludeFile: writeSelectionFile(selections.excludeList, name: "exclude"))
        }
        self.job = job
        Task {
            let exit = await run(args, label: "preview", job: job)
            self.job = nil
            if exit.succeeded {
                self.activeSheet = .preview(PreviewSummary(kind: kind, items: exit.done?.previewItems ?? [],
                                                           textLines: exit.textLines))
            } else {
                self.showFailure(title: "The preview did not work", exit: exit, fallback: "Nothing was changed.")
            }
        }
    }

    /// The user confirmed a fix in its sheet.
    func performFix(_ kind: FixKind) {
        guard let report, !isBusy, !readOnly, report.libraryReachable else { return }
        activeSheet = nil
        if report.type == .tv {
            Task { await performTVApply(report) }
            return
        }
        switch kind {
        case .duplicates: Task { await performCleanUp(report, only: ["duplicate"], title: "Removing duplicates", kind: .duplicates) }
        case .cleanup: Task { await performCleanUp(report, only: ["junk", "sample", "leftover"], title: "Cleaning up", kind: .cleanup) }
        case .artwork: Task { await performArtwork(report) }
        case .tidy: Task { await performTidy(report) }
        case .fixAll: Task { await performFixEverything(report) }
        }
    }

    private func performCleanUp(_ report: LoadedReport, only: [String], title: String, kind: FixKind) async {
        let job = Job(kind: .cleanup, title: title,
                      steps: [kind == .duplicates ? "Move duplicate copies to the holding folder" : "Move junk, samples and leftovers to the holding folder"])
        start(job)
        job.begin(step: 0)
        let exclude = writeSelectionFile(selections.excludeList, name: "exclude")
        let exit = await run(EngineArgs.apply(report: report.reportDir.path, yes: true, excludeFile: exclude, only: only),
                             label: kind == .duplicates ? "duplicates" : "clean-up", job: job)
        job.finish(step: 0, ok: exit.succeeded)
        reportIsStale = true
        finishJob()
        let outcome = outcome(from: exit, kind: .cleanup)
        activeSheet = .outcome(summary(for: outcome, exit: exit,
                                       title: kind == .duplicates ? "Duplicates removed" : "Clean-up finished", offerRescan: true))
        notify(kind == .duplicates ? "Duplicates removed" : "Clean-up finished", outcome.headline)
    }

    private func performArtwork(_ report: LoadedReport) async {
        let job = Job(kind: .artwork, title: "Downloading missing artwork", steps: ["Download posters, backgrounds and logos"])
        start(job)
        job.begin(step: 0)
        let exit = await run(EngineArgs.artworkFetch(report: report.reportDir.path), label: "artwork", job: job)
        job.finish(step: 0, ok: exit.succeeded)
        reportIsStale = true
        finishJob()
        let sum = exit.done?.summary ?? [:]
        let created = sum["created"]?.int ?? 0
        var lines = ["Added \(created.formatted()) picture\(created == 1 ? "" : "s")."]
        if let nf = sum["not_found"]?.int, nf > 0 { lines.append("\(nf.formatted()) not found online.") }
        if let f = sum["failed"]?.int, f > 0 { lines.append("\(f.formatted()) could not be downloaded.") }
        if exit.interrupted { lines.append("It was stopped early. Everything added so far is on the undo list.") }
        if !exit.succeeded && !exit.interrupted { lines.append(exit.errorMessage ?? "The engine stopped with a problem (code \(exit.code)).") }
        lines.append("Only new files were added. Nothing was moved or deleted. You can undo this from History & Undo.")
        activeSheet = .outcome(OutcomeSummary(title: "Artwork download finished",
                                              symbol: exit.succeeded ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                                              ok: exit.succeeded, lines: lines, runDir: exit.done?.runDir,
                                              logURL: exit.logURL, offerRescan: true))
        loadHistory()
        notify("Artwork download finished", lines[0])
    }

    private func performTidy(_ report: LoadedReport) async {
        let stale = reportIsStale
        var steps = ["Rename and organize your movies", "Scan again to check the result"]
        if stale { steps.insert("Scan again (the library changed since this report)", at: 0) }
        let job = Job(kind: .tidy, title: "Renaming & organizing", steps: steps)
        start(job)
        var step = 0
        var current = report
        if stale {
            job.begin(step: step)
            guard await runScan(library: report.root, type: .movies, noProbe: false, job: job, standalone: false,
                                keepSelections: true), let fresh = self.report else {
                job.finish(step: step, ok: false); finishJob(); return
            }
            current = fresh
            job.finish(step: step, ok: true)
            step += 1
        }
        job.begin(step: step)
        let leave = writeSelectionFile(selections.leaveAloneList, name: "leave alone")
        let exit = await run(EngineArgs.tidy(report: current.reportDir.path, yes: true, leaveAloneFile: leave),
                             label: "tidy", job: job)
        job.finish(step: step, ok: exit.succeeded)
        reportIsStale = true
        let outcome = outcome(from: exit, kind: .tidy)
        if exit.succeeded || exit.done != nil {
            step += 1
            job.begin(step: step)
            let ok = await runScan(library: current.root, type: .movies, noProbe: false, job: job, standalone: false)
            job.finish(step: step, ok: ok)
        }
        finishJob()
        activeSheet = .outcome(summary(for: outcome, exit: exit, title: "Rename & organize finished", offerRescan: reportIsStale))
        notify("Rename & organize finished", outcome.headline)
    }

    private func performFixEverything(_ report: LoadedReport) async {
        let job = Job(kind: .fixAll, title: "Fixing everything", steps: [
            "Clean up duplicates, junk and samples",
            "Scan again",
            "Rename and organize your movies",
            "Scan again to check the result",
        ])
        start(job)
        var lines: [String] = []

        // 1. Clean up
        job.begin(step: 0)
        let cleanupCount = report.movies.map { $0.automaticCleanupCount - excludedAutomaticCount($0) } ?? 0
        if cleanupCount > 0 && !reportIsStale {
            let exclude = writeSelectionFile(selections.excludeList, name: "exclude")
            let exit = await run(EngineArgs.apply(report: report.reportDir.path, yes: true, excludeFile: exclude),
                                 label: "clean-up", job: job)
            reportIsStale = true
            let o = outcome(from: exit, kind: .cleanup)
            lines.append(o.headline)
            guard exit.succeeded, !job.cancelRequested else {
                job.finish(step: 0, ok: false)
                finishJob()
                activeSheet = .outcome(summary(for: o, exit: exit, title: exit.interrupted ? "Stopped" : "The clean-up had problems",
                                               offerRescan: true, extraFirst: ["Media Fixer stopped before renaming anything."]))
                return
            }
        } else {
            lines.append("Nothing needed cleaning up.")
        }
        job.finish(step: 0, ok: true)

        // 2. Scan again
        job.begin(step: 1)
        guard await runScan(library: report.root, type: .movies, noProbe: false, job: job, standalone: false,
                            keepSelections: true), let fresh = self.report, !job.cancelRequested else {
            job.finish(step: 1, ok: false); finishJob(); return
        }
        job.finish(step: 1, ok: true)

        // 3. Rename & organize
        job.begin(step: 2)
        if fresh.movies?.layout.contains(where: { $0.willRename && !selections.leaveAlone.contains($0.id) }) == true {
            let leave = writeSelectionFile(selections.leaveAloneList, name: "leave alone")
            let exit = await run(EngineArgs.tidy(report: fresh.reportDir.path, yes: true, leaveAloneFile: leave),
                                 label: "tidy", job: job)
            reportIsStale = true
            let o = outcome(from: exit, kind: .tidy)
            lines.append(o.headline)
            guard exit.succeeded, !job.cancelRequested else {
                job.finish(step: 2, ok: false)
                finishJob()
                activeSheet = .outcome(summary(for: o, exit: exit, title: exit.interrupted ? "Stopped" : "Renaming had problems",
                                               offerRescan: true, extraFirst: lines))
                return
            }
        } else {
            lines.append("No names needed changing.")
        }
        job.finish(step: 2, ok: true)

        // 4. Scan again
        job.begin(step: 3)
        let ok = await runScan(library: fresh.root, type: .movies, noProbe: false, job: job, standalone: false)
        job.finish(step: 3, ok: ok)
        finishJob()
        if ok {
            finalSummary = lines
            screen = .success
            notify("Your library is tidy", lines.joined(separator: " "))
        }
    }

    private func performTVApply(_ report: LoadedReport) async {
        let job = Job(kind: .fixAll, title: "Fixing your TV shows", steps: ["Rename episodes and move duplicates and junk", "Scan again to check the result"])
        start(job)
        job.begin(step: 0)
        let exclude = writeSelectionFile(selections.excludeList + selections.leaveAloneList, name: "tv exclude")
        let exit = await run(EngineArgs.apply(type: .tv, report: report.reportDir.path, yes: true, excludeFile: exclude),
                             label: "tv apply", job: job)
        job.finish(step: 0, ok: exit.succeeded)
        reportIsStale = true
        let o = outcome(from: exit, kind: .tv)
        if exit.succeeded {
            job.begin(step: 1)
            let ok = await runScan(library: report.root, type: .tv, noProbe: false, job: job, standalone: false)
            job.finish(step: 1, ok: ok)
        }
        finishJob()
        activeSheet = .outcome(summary(for: o, exit: exit, title: "TV shows fixed", offerRescan: reportIsStale))
        notify("TV shows fixed", o.headline)
    }

    // MARK: - History & undo

    func loadHistory() {
        guard let report, let paths, !readOnly else {
            historyState = readOnly ? .failed("History is switched off in this test mode.") : .idle
            return
        }
        guard report.libraryReachable else {
            historyState = .failed("The library folder can't be found right now. Is the drive connected?")
            return
        }
        historyState = .loading
        let proc = makeProcess(EngineArgs.history(library: report.root), label: "history", paths: paths)
        Task {
            let result = await Task.detached { proc.runCollecting(timeout: 60) }.value
            guard let exit = result.exit else {
                self.historyState = .failed("Media Fixer could not read the history.")
                return
            }
            let text = exit.textLines.joined(separator: "\n")
            if exit.succeeded, let runs = HistoryRun.decodeList(Data(text.utf8)) {
                self.history = runs.sorted { ($0.date ?? .distantPast) > ($1.date ?? .distantPast) }
                self.historyState = .loaded
            } else if exit.succeeded && text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                self.history = []
                self.historyState = .loaded
            } else {
                let tail = EngineProcess.logTail(exit.logURL, maxBytes: 800)
                let message = exit.errorMessage
                    ?? (tail.contains("invalid choice") ? "This version of the Media Fixer engine can't list past changes yet." : "Media Fixer could not read the history.")
                self.historyState = .failed(message)
            }
        }
    }

    func requestUndo(_ run: HistoryRun) {
        guard !readOnly, !isBusy else { return }
        activeSheet = .confirmUndo(run)
    }

    func performUndo(_ runInfo: HistoryRun) {
        activeSheet = nil
        guard !readOnly, !isBusy else { return }
        let job = Job(kind: .undo, title: "Undoing: \(runInfo.kindTitle)", steps: [])
        start(job)
        Task {
            let exit = await run(runInfo.kind == "artwork" ? EngineArgs.artworkUndo(runDir: runInfo.runDir)
                                          : EngineArgs.undo(runDir: runInfo.runDir, tv: runInfo.isTV), label: "undo", job: job)
            self.reportIsStale = true
            self.finishJob()
            let o = self.outcome(from: exit, kind: .undo)
            self.activeSheet = .outcome(self.summary(for: o, exit: exit, title: exit.succeeded ? "Undo finished" : "Undo had problems",
                                                     offerRescan: true))
            self.loadHistory()
            self.notify("Undo finished", o.headline)
        }
    }

    // MARK: - Running the engine

    private func preflightOK() -> Bool {
        if paths == nil {
            alert = AlertInfo(title: setupProblem?.errorDescription ?? "Media Fixer is not ready",
                              message: setupProblem?.helpText ?? "Please wait a moment and try again.")
            return false
        }
        return !isBusy
    }

    private func makeProcess(_ args: [String], label: String, paths: EnginePaths) -> EngineProcess {
        let log = home.appendingPathComponent("logs").appendingPathComponent("\(DateParsing.folderStamp()) \(label).log")
        return EngineProcess(executable: paths.python, arguments: args,
                             environment: EngineLocator.environment(engineDir: paths.engineDir, home: home, base: environment),
                             logURL: log, workingDirectory: home)
    }

    private func run(_ args: [String], label: String, job: Job) async -> EngineExit {
        guard let paths else { return EngineExit(status: -1, errorMessage: "Python was not found.") }
        let proc = makeProcess(args, label: label, paths: paths)
        job.process = proc
        job.logURL = proc.logURL
        return await withCheckedContinuation { (cont: CheckedContinuation<EngineExit, Never>) in
            do {
                try proc.start(onEvent: { [weak job] ev in job?.handle(ev) },
                               onExit: { exit in cont.resume(returning: exit) })
            } catch {
                cont.resume(returning: EngineExit(status: -1, errorMessage: "Python could not be started: \(error.localizedDescription)",
                                                  logURL: proc.logURL))
            }
        }
    }

    private func start(_ job: Job) {
        self.job = job
        screen = .working
        activity = ProcessInfo.processInfo.beginActivity(options: [.idleSystemSleepDisabled, .userInitiated],
                                                         reason: "Media Fixer is working on your library")
    }

    private func finishJob() {
        job = nil
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
        if screen == .working { screen = report == nil ? .welcome : .results }
    }

    func cancelJob() {
        guard let job else { return }
        job.cancelRequested = true
        // A scan changes nothing, so it may be stopped hard if it does not answer.
        job.process?.interrupt(escalateAfter: job.changesFiles ? nil : 8)
    }

    /// For quitting: stop a scan; refuse while files are being moved.
    func stopForQuit() -> Bool {
        guard let job else { return true }
        if job.changesFiles { return false }
        job.process?.interrupt(escalateAfter: 2)
        _ = job.process?.waitForExit(timeout: 4)
        return true
    }

    private func outcome(from exit: EngineExit, kind: RunOutcome.Kind) -> RunOutcome {
        if let resultPath = exit.done?.result,
           let o = RunOutcome.from(resultFile: URL(fileURLWithPath: resultPath), kind: kind) {
            return o
        }
        var o = RunOutcome.from(object: exit.done?.summary ?? [:], kind: kind)
        if let raw = exit.done?.raw, o.moved == 0 && o.renamed == 0 { o = RunOutcome.from(object: raw, kind: kind) }
        o.interrupted = o.interrupted || exit.interrupted
        o.runDir = o.runDir ?? exit.done?.runDir
        return o
    }

    private func summary(for o: RunOutcome, exit: EngineExit, title: String, offerRescan: Bool,
                         extraFirst: [String] = []) -> OutcomeSummary {
        var lines = extraFirst
        lines.append(o.headline)
        if o.interrupted { lines.append("It was stopped early. Everything done so far is on the undo list.") }
        if !o.failed.isEmpty { lines.append("\(o.failed.count.formatted()) item\(o.failed.count == 1 ? " was" : "s were") left where they were.") }
        if o.skipped > 0 { lines.append("\(o.skipped.formatted()) item\(o.skipped == 1 ? " was" : "s were") left alone because they changed since the scan.") }
        if o.unsure > 0 { lines.append("\(o.unsure.formatted()) movie\(o.unsure == 1 ? "" : "s") kept their names because Media Fixer was not sure.") }
        if !exit.succeeded && !exit.interrupted {
            lines.append(exit.errorMessage ?? "The engine stopped with a problem (code \(exit.code)).")
        }
        lines.append("Nothing was deleted. Every change can be undone from History & Undo.")
        return OutcomeSummary(title: title, symbol: exit.succeeded ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                              ok: exit.succeeded, lines: lines, details: Array(o.failed.prefix(50)),
                              runDir: o.runDir ?? exit.done?.runDir, logURL: exit.logURL, offerRescan: offerRescan)
    }

    private func showFailure(title: String, exit: EngineExit, fallback: String) {
        var message = exit.errorMessage ?? ""
        if message.isEmpty {
            let tail = EngineProcess.logTail(exit.logURL, maxBytes: 1500)
                .split(separator: "\n").suffix(6).joined(separator: "\n")
            message = tail.isEmpty ? "The engine stopped with code \(exit.code)." : tail
        }
        alert = AlertInfo(title: title, message: message + "\n\n" + fallback, logURL: exit.logURL)
    }

    // MARK: - Helpers for the views

    func openFullReport() {
        guard let url = report?.reportHTML else { toast = "This report has no web page."; return }
        NSWorkspace.shared.open(url)
    }

    func showLibraryInFinder() {
        guard let report else { return }
        if report.libraryReachable {
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: report.root)])
        } else {
            NSWorkspace.shared.activateFileViewerSelecting([report.reportDir])
        }
    }

    func reveal(relpath: String) {
        guard let report, report.libraryReachable, !readOnly else { return }
        let url = URL(fileURLWithPath: report.root).appendingPathComponent(relpath)
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else {
            toast = "That file is not there any more."
        }
    }

    // MARK: File actions (Finder, Quick Look, Trash)

    func absoluteURL(_ relpath: String) -> URL? {
        guard let report, !report.root.isEmpty else { return nil }
        return URL(fileURLWithPath: report.root).appendingPathComponent(relpath)
    }

    var canTouchFiles: Bool { report?.libraryReachable == true && !readOnly }

    /// Reveals every path at once.
    func reveal(relpaths: [String]) {
        guard canTouchFiles else { toast = "The library folder can't be found right now."; return }
        let urls = relpaths.compactMap(absoluteURL).filter { FileManager.default.fileExists(atPath: $0.path) }
        if urls.isEmpty { toast = "That file is not there any more."; return }
        NSWorkspace.shared.activateFileViewerSelecting(urls)
    }

    func revealSelected() { reveal(relpaths: selectedPaths) }

    func quickLook(relpaths: [String]) {
        guard canTouchFiles, let first = relpaths.compactMap(absoluteURL).first(where: { FileManager.default.fileExists(atPath: $0.path) }) else {
            toast = "That file is not there any more."; return
        }
        quickLookURL = first
    }

    func copyPaths(_ relpaths: [String]) {
        let text = relpaths.compactMap(absoluteURL).map(\.path).joined(separator: "\n")
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    func requestTrash(_ relpaths: [String]) {
        guard canTouchFiles, !isBusy else { toast = "Not available right now."; return }
        let existing = relpaths.filter { rel in absoluteURL(rel).map { FileManager.default.fileExists(atPath: $0.path) } ?? false }
        guard !existing.isEmpty else { toast = "That file is not there any more."; return }
        pendingTrash = TrashRequest(relpaths: existing)
    }

    func performTrash(_ req: TrashRequest) {
        pendingTrash = nil
        var done = 0, failed = 0
        for rel in req.relpaths {
            guard let url = absoluteURL(rel) else { continue }
            do {
                try FileManager.default.trashItem(at: url, resultingItemURL: nil)
                trashed.insert(rel); done += 1
            } catch { failed += 1 }
        }
        if done > 0 { reportIsStale = true }
        toast = failed == 0
            ? "Moved \(done) item\(done == 1 ? "" : "s") to the Trash. Scan again to refresh the lists."
            : "Moved \(done) to the Trash; \(failed) could not be moved."
    }

    func isTrashed(_ rel: String) -> Bool { trashed.contains(rel) }

    func revealHolding(_ runDir: String?) {
        let path = runDir ?? report?.holdingDir ?? ""
        guard !path.isEmpty else { return }
        let url = URL(fileURLWithPath: path)
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else {
            toast = "The holding folder is not there (yet)."
        }
    }

    func openLog(_ url: URL?) {
        guard let url else { return }
        NSWorkspace.shared.open(url)
    }

    func goHome() {
        guard !isBusy else { return }
        screen = .welcome
    }

    // MARK: - Recents

    private func loadRecents() {
        guard let data = UserDefaults.standard.data(forKey: "recentLibraries"),
              let list = try? JSONDecoder().decode([RecentLibrary].self, from: data) else { return }
        recents = list
    }

    private func remember(_ r: RecentLibrary) {
        recents.removeAll { $0.path == r.path }
        recents.insert(r, at: 0)
        if recents.count > 8 { recents.removeLast(recents.count - 8) }
        if let data = try? JSONEncoder().encode(recents) { UserDefaults.standard.set(data, forKey: "recentLibraries") }
    }

    func forget(_ r: RecentLibrary) {
        recents.removeAll { $0.path == r.path }
        if let data = try? JSONEncoder().encode(recents) { UserDefaults.standard.set(data, forKey: "recentLibraries") }
    }

    // MARK: - Notifications

    private func notify(_ title: String, _ body: String) {
        guard Bundle.main.bundleIdentifier != nil, !NSApp.isActive else { return }
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
        }
    }
}

/// Guesses Movies vs TV from the first few hundred names in a folder.
enum LibraryGuess {
    static func guessType(_ folder: URL) -> LibraryType {
        let fm = FileManager.default
        guard let top = try? fm.contentsOfDirectory(atPath: folder.path) else { return .movies }
        let episode = try! NSRegularExpression(pattern: #"(?i)(\bs\d{1,2}\s?e\d{1,3}\b|\b\d{1,2}x\d{2}\b|^season \d+$|\bseason[ ._-]?\d{1,2}\b)"#)
        var looked = 0, tvish = 0
        func check(_ name: String) {
            looked += 1
            if episode.firstMatch(in: name, range: NSRange(name.startIndex..., in: name)) != nil { tvish += 1 }
        }
        for name in top.prefix(60) where !name.hasPrefix(".") {
            check(name)
            let sub = folder.appendingPathComponent(name)
            var isDir: ObjCBool = false
            if fm.fileExists(atPath: sub.path, isDirectory: &isDir), isDir.boolValue,
               let inner = try? fm.contentsOfDirectory(atPath: sub.path) {
                for n in inner.prefix(8) where !n.hasPrefix(".") { check(n) }
            }
            if looked > 300 { break }
        }
        return looked > 0 && Double(tvish) / Double(looked) > 0.25 ? .tv : .movies
    }
}
