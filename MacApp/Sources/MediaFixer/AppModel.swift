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
    /// Bumped for every history request and every report change: an answer
    /// for an older request or another report is dropped.
    @ObservationIgnored private var historyGeneration = 0
    /// Why the last scan inside a multi-step job did not finish (nil when it did).
    @ObservationIgnored private var lastScanProblem: String?
    /// The running `history` engine run (stopped when the app quits).
    @ObservationIgnored private var historyProcess: EngineProcess?
    /// Move to Trash asked for while History was not loaded yet: these paths are
    /// looked at again once it has loaded (nil = nothing waiting).
    @ObservationIgnored private var trashAwaitingHistory: [String]?

    var recents: [RecentLibrary] = []
    private var activity: NSObjectProtocol?
    /// Set by the window so non-view code can open other windows (About).
    @ObservationIgnored var openWindowAction: ((String) -> Void)?
    /// Set by the window: SwiftUI's openSettings action (macOS 14+).
    @ObservationIgnored var openSettingsAction: (() -> Void)?

    /// Library Stats, the damaged-video check and the TV split (their own engine runs).
    let tools = LibraryToolsStore()
    /// The media server (Plex, Jellyfin, Emby, Kodi) to tell to rescan after a fix.
    let mediaServer = MediaServerStore.shared
    /// The open "Add New Downloads" sheet's store (nil when the sheet is closed).
    var intake: IntakeStore?

    init() {
        let env = ProcessInfo.processInfo.environment
        home = EngineLocator.homeDirectory(environment: env)
        readOnly = env["PLEXFIXER_APP_READONLY"] == "1"
        EngineLocator.prepareHome(home)
        loadRecents()
        tools.attach(self)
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
        mediaServer.attach(paths: paths, home: home)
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

    /// A job is running, or a library tool (the TV split, adding downloads) is moving files.
    var isBusy: Bool { job != nil || tools.isMovingFiles || intakeIsMovingFiles }
    private var intakeIsMovingFiles: Bool {
        guard let intake else { return false }
        return intake.isBusy && intake.phase != .scanning
    }

    /// File ▸ Add New Downloads… (and the Welcome screen): opens the intake sheet for the
    /// chosen movie library. The store lives as long as the sheet is open.
    func openIntake() {
        guard intake == nil else { return }
        guard !isBusy else { toast = busyMessage; return }
        let library = (report?.type == .movies && !(report?.root ?? "").isEmpty) ? report?.root
            : (chosenType == .movies ? chosenFolder?.path : nil)
        let store = IntakeStore(home: home, paths: paths, ffprobePath: ffprobePath, library: library, readOnly: readOnly)
        // A job started from the menu bar while the sheet is open (Scan Again, a fix, Write Info
        // Files) or a TV split moving files: the sheet must not scan or add at the same time.
        store.isBlocked = { [weak self] in
            guard let self else { return false }
            return self.job != nil || self.tools.isMovingFiles
        }
        intake = store
    }

    /// The intake sheet closed: drop its store (it refuses to stop while files move).
    func closeIntake() {
        guard let intake else { return }
        if intake.stopForClose() {
            // New movies were added to (or taken back out of) the library: the report is out of date.
            // changedLibrary stays set after "Look Again" and after an Add that partly failed,
            // where the phase is no longer .finished.
            if intake.changedLibrary {
                if report != nil { reportIsStale = true }
                historyChanged()
                if let library = intake.changedLibraryFolder, !library.isEmpty {
                    tellMediaServer(library: library, type: .movies)
                }
            }
            self.intake = nil
        }
    }
    let busyMessage = String(localized: "Media Fixer is busy. Wait for it to finish, or press Stop.")
    let intakeOpenMessage = String(localized: "Close Add New Downloads first.")

    // MARK: - Choosing a library

    func chooseFolder() {
        let panel = NSOpenPanel()
        panel.title = String(localized: "Choose your library folder")
        panel.message = String(localized: "Pick the folder that holds all your movie (or TV show) folders.")
        panel.prompt = String(localized: "Choose")
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url { setChosenFolder(url) }
    }

    func setChosenFolder(_ url: URL, type: LibraryType? = nil) {
        guard !isBusy else { toast = busyMessage; return }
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
        panel.title = String(localized: "Open a previous report")
        panel.message = String(localized: "Pick a report folder (it has plan.json or tv-plan.json in it).")
        panel.prompt = String(localized: "Open")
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
            alert = AlertInfo(title: String(localized: "That report was not found"), message: url.path)
            return false
        }
        let folder = isDir.boolValue ? url : url.deletingLastPathComponent()
        let candidates: [(URL, LibraryType)] = isDir.boolValue
            ? [(folder.appendingPathComponent("plan.json"), .movies), (folder.appendingPathComponent("tv-plan.json"), .tv)]
            : [(url, url.lastPathComponent.hasPrefix("tv-") ? .tv : .movies)]
        guard let (planURL, type) = candidates.first(where: { FileManager.default.fileExists(atPath: $0.0.path) }) else {
            alert = AlertInfo(title: String(localized: "No report in that folder"),
                              message: String(localized: "A report folder has a file called plan.json (movies) or tv-plan.json (TV shows) in it."))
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
            historyGeneration += 1
            trashAwaitingHistory = nil
            // Rescan (and the Welcome screen) now mean this report's library.
            if !loaded.root.isEmpty {
                chosenFolder = URL(fileURLWithPath: loaded.root)
                chosenType = loaded.type
                suggestedType = nil
            }
            search = ""
            if !ResultSection.sections(for: loaded.type).contains(section) { section = .overview }
            // While a job runs (a scan inside Fix Everything) the progress screen stays up.
            if job == nil { screen = .results }
            if !loaded.root.isEmpty {
                remember(RecentLibrary(path: loaded.root, type: loaded.type, lastScan: loaded.createdAt, lastReport: folder.path))
            }
            return true
        } catch {
            alert = AlertInfo(title: String(localized: "The report could not be read"),
                              message: String(localized: "\(planURL.lastPathComponent) in \(folder.path) is damaged or not a Media Fixer report.\n\n\(error.localizedDescription)"))
            return false
        }
    }

    // MARK: - Scanning

    /// Starts a scan of the chosen folder (Welcome screen) or of the loaded library.
    func startScan(folder: String? = nil, type: LibraryType? = nil, noProbe: Bool = false) {
        // No folder given means "scan again": the loaded report's library and type,
        // never a folder picked earlier for another library.
        let library: String?
        let libType: LibraryType
        if let folder {
            library = folder
            libType = type ?? chosenType
        } else if let report, !report.root.isEmpty {
            library = report.root
            libType = type ?? report.type
        } else {
            library = chosenFolder?.path
            libType = type ?? chosenType
        }
        guard let library, !library.isEmpty else { chooseFolder(); return }
        guard !readOnly else { toast = String(localized: "Scanning is switched off in this test mode."); return }
        guard !isBusy else { toast = busyMessage; return }
        guard intake == nil else { toast = intakeOpenMessage; return }
        guard preflightOK() else { return }
        chosenFolder = URL(fileURLWithPath: library)
        chosenType = libType
        let options = ScanOptions(defaults: .standard)
        if options.useProbe && !noProbe && ffprobePath == nil {
            activeSheet = .ffprobeMissing(library: library, type: libType)
            return
        }
        let job = Job(kind: .scan, title: String(localized: "Scanning \((library as NSString).lastPathComponent)"), steps: [])
        Task {
            let ok = await runScan(library: library, type: libType, noProbe: noProbe, job: job, standalone: true)
            if ok { self.notify(String(localized: "Scan finished"), String(localized: "\((library as NSString).lastPathComponent) is ready to review.")) }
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
        lastScanProblem = nil
        if standalone { start(job) }
        let exit = await run(args, label: "scan", job: job)
        if exit.succeeded {
            let planPath = exit.done?.plan
                ?? outDir.appendingPathComponent(type == .tv ? "tv-plan.json" : "plan.json").path
            let reportDir = exit.done?.reportDir.map { URL(fileURLWithPath: $0) } ?? outDir
            let target = FileManager.default.fileExists(atPath: planPath) ? URL(fileURLWithPath: planPath) : reportDir
            let ok = await openReport(at: target, keepSelections: keepSelections)
            if ok, type == .movies, let dir = self.report?.reportDir { tools.refreshInsights(reportDir: dir) }
            if !ok && !standalone { lastScanProblem = String(localized: "The new report could not be read.") }
            if standalone { finishJob() }
            return ok
        }
        if !standalone {
            // Inside a multi-step job files may already have moved: the caller
            // reports what happened, never "nothing was changed".
            if exit.ffprobeMissing {
                lastScanProblem = String(localized: "ffprobe, the video checker, was not found.")
            } else if exit.interrupted || job.cancelRequested {
                lastScanProblem = String(localized: "The scan was stopped.")
            } else {
                lastScanProblem = exit.errorMessage ?? String(localized: "The scan stopped with a problem (code \(String(exit.code))).")
            }
            return false
        }
        finishJob()
        if exit.ffprobeMissing {
            activeSheet = .ffprobeMissing(library: library, type: type)
        } else if exit.interrupted {
            toast = String(localized: "The scan was stopped. Nothing in your library was changed.")
        } else {
            showFailure(title: String(localized: "The scan did not finish"), exit: exit,
                        fallback: String(localized: "Nothing in your library was changed."))
        }
        return false
    }

    // MARK: - Fixing

    enum FixReadiness: Equatable { case ok, noReport, readOnly, unreachable, busy, intakeOpen, nothing }

    func readiness(for kind: FixKind) -> FixReadiness {
        guard let report else { return .noReport }
        if readOnly { return .readOnly }
        if isBusy { return .busy }
        // The "Add New Downloads" sheet may scan or add while it is open: one thing at a time.
        if intake != nil { return .intakeOpen }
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
            let approved = TVFeatureStore.shared.reportDir?.standardizedFileURL == report.reportDir.standardizedFileURL
                ? TVFeatureStore.shared.approvedList.count : 0
            return (t.renameCount + t.holdCount + approved) > 0 ? .ok : .nothing
        }
        return .noReport
    }

    func readinessHelp(_ r: FixReadiness) -> String {
        switch r {
        case .ok: return ""
        case .noReport: return String(localized: "Scan a library first.")
        case .readOnly: return String(localized: "Fixing is switched off in this test mode.")
        case .unreachable: return String(localized: "The library folder can't be found right now. Is the drive connected?")
        case .busy: return String(localized: "Media Fixer is busy. Wait for it to finish.")
        case .intakeOpen: return intakeOpenMessage
        case .nothing: return String(localized: "There is nothing to do here.")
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
        if report?.type == .tv && kind != .fixAll { toast = String(localized: "For TV shows, use Fix Everything."); return }
        if kind == .artwork && !report!.libraryReachable { toast = readinessHelp(.unreachable); return }
        let r = readiness(for: kind)
        guard r == .ok else {
            toast = readinessHelp(r)
            return
        }
        activeSheet = .confirm(kind)
    }

    /// Writes a selection list for the engine. `.success(nil)` when the list is
    /// empty, `.failure` with a plain-English reason when it could not be saved.
    private func writeSelectionFile(_ list: [String], name: String) -> Result<String?, SelectionSaveError> {
        do {
            return .success(try Selections.writeList(list, named: name, in: home.appendingPathComponent("selections"))?.path)
        } catch {
            return .failure(SelectionSaveError(message: error.localizedDescription))
        }
    }

    /// Fail closed: the path to pass the engine, or nil after telling the user that
    /// their choices could not be saved. Without the file a run with --yes would
    /// also move or rename what the user said to keep, so callers must stop.
    private func selectionFileOrStop(_ list: [String], name: String) -> String?? {
        switch writeSelectionFile(list, name: name) {
        case .success(let path): return .some(path)
        case .failure(let err):
            alert = AlertInfo(title: String(localized: "Your choices could not be saved"),
                              message: String(localized: "Media Fixer did not start, so nothing was changed.\n\n\(err.message)"))
            return nil
        }
    }

    /// Runs the engine without --yes and shows what it would do.
    func showPreview(_ kind: FixKind) {
        guard let report, let paths, !isBusy, !readOnly, intake == nil else { return }
        _ = paths
        let job = Job(kind: .preview, title: String(localized: "Working out exactly what will happen"), steps: [])
        let args: [String]
        switch (report.type, kind) {
        case (.tv, _):
            guard let exclude = selectionFileOrStop(selections.excludeList + selections.leaveAloneList, name: "tv exclude") else { return }
            var a = EngineArgs.apply(type: .tv, report: report.reportDir.path, yes: false, excludeFile: exclude)
            if let approve = TVFeatureStore.shared.writeApproveFile(for: report.reportDir, home: home) {
                a.insert(contentsOf: ["--approve", approve], at: a.count - 1)
            }
            args = a
        case (.movies, .tidy):
            guard let leave = selectionFileOrStop(selections.leaveAloneList, name: "leave alone") else { return }
            args = EngineArgs.tidy(report: report.reportDir.path, yes: false, leaveAloneFile: leave)
        case (.movies, .artwork):
            args = EngineArgs.artworkFetch(report: report.reportDir.path, yes: false)
        case (.movies, .duplicates):
            guard let exclude = selectionFileOrStop(selections.excludeList, name: "exclude") else { return }
            args = EngineArgs.apply(report: report.reportDir.path, yes: false, excludeFile: exclude, only: ["duplicate"])
        case (.movies, .cleanup):
            guard let exclude = selectionFileOrStop(selections.excludeList, name: "exclude") else { return }
            args = EngineArgs.apply(report: report.reportDir.path, yes: false, excludeFile: exclude,
                                    only: ["junk", "sample", "leftover"])
        case (.movies, _):
            guard let exclude = selectionFileOrStop(selections.excludeList, name: "exclude") else { return }
            args = EngineArgs.apply(report: report.reportDir.path, yes: false, excludeFile: exclude)
        }
        self.job = job
        Task {
            let exit = await run(args, label: "preview", job: job)
            self.job = nil
            if exit.succeeded {
                self.activeSheet = .preview(PreviewSummary(kind: kind, items: exit.done?.previewItems ?? [],
                                                           textLines: exit.textLines))
            } else {
                self.showFailure(title: String(localized: "The preview did not work"), exit: exit, fallback: String(localized: "Nothing was changed."))
            }
        }
    }

    /// The user confirmed a fix in its sheet.
    func performFix(_ kind: FixKind) {
        guard let report, !isBusy, !readOnly, report.libraryReachable, intake == nil else { return }
        activeSheet = nil
        if report.type == .tv {
            Task { await performTVApply(report) }
            return
        }
        switch kind {
        case .duplicates: Task { await performCleanUp(report, only: ["duplicate"], title: String(localized: "Removing duplicates"), kind: .duplicates) }
        case .cleanup: Task { await performCleanUp(report, only: ["junk", "sample", "leftover"], title: String(localized: "Cleaning up"), kind: .cleanup) }
        case .artwork: Task { await performArtwork(report) }
        case .tidy: Task { await performTidy(report) }
        case .fixAll: Task { await performFixEverything(report) }
        }
    }

    private func performCleanUp(_ report: LoadedReport, only: [String], title: String, kind: FixKind) async {
        guard let exclude = selectionFileOrStop(selections.excludeList, name: "exclude") else { return }
        let job = Job(kind: .cleanup, title: title,
                      steps: [kind == .duplicates ? String(localized: "Move duplicate copies to the holding folder") : String(localized: "Move junk, samples and leftovers to the holding folder")])
        start(job)
        job.begin(step: 0)
        let exit = await run(EngineArgs.apply(report: report.reportDir.path, yes: true, excludeFile: exclude, only: only),
                             label: kind == .duplicates ? "duplicates" : "clean-up", job: job)
        job.finish(step: 0, ok: exit.succeeded)
        reportIsStale = true
        finishJob()
        let outcome = outcome(from: exit, kind: .cleanup)
        activeSheet = .outcome(summary(for: outcome, exit: exit,
                                       title: kind == .duplicates ? String(localized: "Duplicates removed") : String(localized: "Clean-up finished"), offerRescan: true))
        historyChanged()
        if exit.done != nil || exit.succeeded { tellMediaServer(library: report.root, type: .movies) }
        notify(kind == .duplicates ? String(localized: "Duplicates removed") : String(localized: "Clean-up finished"), outcome.headline)
    }

    private func performArtwork(_ report: LoadedReport) async {
        let job = Job(kind: .artwork, title: String(localized: "Downloading missing artwork"), steps: [String(localized: "Download posters, backgrounds and logos")])
        start(job)
        job.begin(step: 0)
        let exit = await run(EngineArgs.artworkFetch(report: report.reportDir.path), label: "artwork", job: job)
        job.finish(step: 0, ok: exit.succeeded)
        reportIsStale = true
        finishJob()
        let sum = exit.done?.summary ?? [:]
        let created = sum["created"]?.int ?? 0
        var lines = [created == 1 ? String(localized: "Added 1 picture.") : String(localized: "Added \(created.formatted()) pictures.")]
        if let nf = sum["not_found"]?.int, nf > 0 { lines.append(String(localized: "\(nf.formatted()) not found online.")) }
        if let f = sum["failed"]?.int, f > 0 { lines.append(String(localized: "\(f.formatted()) could not be downloaded.")) }
        if exit.interrupted { lines.append(String(localized: "It was stopped early. Everything added so far is on the undo list.")) }
        if !exit.succeeded && !exit.interrupted { lines.append(exit.errorMessage ?? String(localized: "The engine stopped with a problem (code \(String(exit.code))).")) }
        lines.append(String(localized: "Only new files were added. Nothing was moved or deleted. You can undo this from History & Undo."))
        activeSheet = .outcome(OutcomeSummary(title: String(localized: "Artwork download finished"),
                                              symbol: exit.succeeded ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                                              ok: exit.succeeded, lines: lines, runDir: exit.done?.runDir,
                                              logURL: exit.logURL, offerRescan: true))
        loadHistory()
        if created > 0 { tellMediaServer(library: report.root, type: .movies) }
        notify(String(localized: "Artwork download finished"), lines[0])
    }

    /// A multi-step job ended early (a scan did not finish, or Stop was pressed):
    /// shows what was done so far, never "nothing was changed".
    private func showUnfinished(title: String, lines: [String], runDir: String?, logURL: URL?) {
        var all = lines.filter { !$0.isEmpty }
        all.append(String(localized: "Nothing was deleted. Every change can be undone from History & Undo."))
        let holding = runDir ?? report.flatMap { $0.holdingDir.isEmpty ? nil : $0.holdingDir }
        activeSheet = .outcome(OutcomeSummary(title: title, symbol: "exclamationmark.triangle.fill", ok: false,
                                              lines: all, runDir: holding, logURL: logURL, offerRescan: true))
        historyChanged()
    }

    /// "The final check scan did not finish" plus why.
    private func scanProblemLine(_ lead: String) -> String {
        guard let p = lastScanProblem, !p.isEmpty else { return lead }
        return String(localized: "\(lead) \(p)")
    }

    private func performTidy(_ report: LoadedReport) async {
        // Save the choices before anything starts (they survive the rescans below).
        guard let leave = selectionFileOrStop(selections.leaveAloneList, name: "leave alone") else { return }
        let stale = reportIsStale
        var steps = [String(localized: "Rename and organize your movies"), String(localized: "Scan again to check the result")]
        if stale { steps.insert(String(localized: "Scan again (the library changed since this report)"), at: 0) }
        let job = Job(kind: .tidy, title: String(localized: "Renaming & organizing"), steps: steps)
        start(job)
        var step = 0
        var current = report
        if stale {
            job.begin(step: step)
            let scanned = await runScan(library: report.root, type: .movies, noProbe: false, job: job, standalone: false,
                                        keepSelections: true)
            guard scanned, let fresh = self.report, !job.cancelRequested else {
                job.finish(step: step, ok: false)
                finishJob()
                showUnfinished(title: job.cancelRequested ? String(localized: "Stopped") : String(localized: "The scan did not finish"),
                               lines: [scanProblemLine(String(localized: "Media Fixer scans the library again before renaming, and that scan did not finish.")),
                                       String(localized: "Nothing was renamed.")],
                               runDir: nil, logURL: job.logURL)
                return
            }
            current = fresh
            job.finish(step: step, ok: true)
            step += 1
        }
        job.begin(step: step)
        let exit = await run(EngineArgs.tidy(report: current.reportDir.path, yes: true, leaveAloneFile: leave),
                             label: "tidy", job: job)
        job.finish(step: step, ok: exit.succeeded)
        reportIsStale = true
        let outcome = outcome(from: exit, kind: .tidy)
        var extra: [String] = []
        if (exit.succeeded || exit.done != nil) && !job.cancelRequested {
            step += 1
            job.begin(step: step)
            let ok = await runScan(library: current.root, type: .movies, noProbe: false, job: job, standalone: false)
            job.finish(step: step, ok: ok)
            if !ok { extra.append(scanProblemLine(String(localized: "The final check scan did not finish."))) }
        }
        finishJob()
        activeSheet = .outcome(summary(for: outcome, exit: exit, title: String(localized: "Rename & organize finished"), offerRescan: reportIsStale,
                                       extraLast: extra))
        historyChanged()
        if exit.done != nil || exit.succeeded { tellMediaServer(library: current.root, type: .movies) }
        notify(String(localized: "Rename & organize finished"), outcome.headline)
    }

    private func performFixEverything(_ report: LoadedReport) async {
        // Save the choices before anything starts (they survive the rescans below).
        guard let exclude = selectionFileOrStop(selections.excludeList, name: "exclude"),
              let leave = selectionFileOrStop(selections.leaveAloneList, name: "leave alone") else { return }
        let stale = reportIsStale
        var titles = [
            String(localized: "Clean up duplicates, junk and samples"),
            String(localized: "Scan again"),
            String(localized: "Rename and organize your movies"),
            String(localized: "Scan again to check the result"),
        ]
        if stale { titles.insert(String(localized: "Scan again (the library changed since this report)"), at: 0) }
        let job = Job(kind: .fixAll, title: String(localized: "Fixing everything"), steps: titles)
        start(job)
        var lines: [String] = []
        var lastRunDir: String?
        var step = 0
        var current = report

        // 0. The library changed since this report: scan first, then clean up from the fresh plan.
        if stale {
            job.begin(step: step)
            let scanned = await runScan(library: report.root, type: .movies, noProbe: false, job: job, standalone: false,
                                        keepSelections: true)
            guard scanned, let fresh = self.report, !job.cancelRequested else {
                job.finish(step: step, ok: false)
                finishJob()
                showUnfinished(title: job.cancelRequested ? String(localized: "Stopped") : String(localized: "The scan did not finish"),
                               lines: [scanProblemLine(String(localized: "Media Fixer scans the library again before fixing, and that scan did not finish.")),
                                       String(localized: "Nothing was moved or renamed.")],
                               runDir: nil, logURL: job.logURL)
                return
            }
            current = fresh
            job.finish(step: step, ok: true)
            step += 1
        }

        // 1. Clean up
        job.begin(step: step)
        let cleanupCount = current.movies.map { $0.automaticCleanupCount - excludedAutomaticCount($0) } ?? 0
        let cleanedUp = cleanupCount > 0
        if cleanedUp {
            let exit = await run(EngineArgs.apply(report: current.reportDir.path, yes: true, excludeFile: exclude),
                                 label: "clean-up", job: job)
            reportIsStale = true
            let o = outcome(from: exit, kind: .cleanup)
            lines.append(o.headline)
            lastRunDir = o.runDir ?? exit.done?.runDir ?? lastRunDir
            guard exit.succeeded, !job.cancelRequested else {
                job.finish(step: step, ok: false)
                finishJob()
                activeSheet = .outcome(summary(for: o, exit: exit, title: exit.interrupted || job.cancelRequested ? String(localized: "Stopped") : String(localized: "The clean-up had problems"),
                                               offerRescan: true, extraFirst: [String(localized: "Media Fixer stopped before renaming anything.")]))
                historyChanged()
                return
            }
        } else {
            lines.append(String(localized: "Nothing needed cleaning up."))
        }
        job.finish(step: step, ok: true)
        step += 1

        // 2. Scan again (not needed when nothing moved since the scan in step 0)
        job.begin(step: step)
        if cleanedUp || !stale {
            let scanned = await runScan(library: current.root, type: .movies, noProbe: false, job: job, standalone: false,
                                        keepSelections: true)
            guard scanned, let fresh = self.report, !job.cancelRequested else {
                job.finish(step: step, ok: false)
                finishJob()
                showUnfinished(title: job.cancelRequested ? String(localized: "Stopped") : String(localized: "The scan did not finish"),
                               lines: lines + [scanProblemLine(String(localized: "The scan after the clean-up did not finish.")),
                                               String(localized: "Nothing was renamed.")],
                               runDir: lastRunDir, logURL: job.logURL)
                return
            }
            current = fresh
        }
        job.finish(step: step, ok: true)
        step += 1

        // 3. Rename & organize
        job.begin(step: step)
        if current.movies?.layout.contains(where: { $0.willRename && !selections.leaveAlone.contains($0.id) }) == true {
            let exit = await run(EngineArgs.tidy(report: current.reportDir.path, yes: true, leaveAloneFile: leave),
                                 label: "tidy", job: job)
            reportIsStale = true
            let o = outcome(from: exit, kind: .tidy)
            lines.append(o.headline)
            lastRunDir = o.runDir ?? exit.done?.runDir ?? lastRunDir
            guard exit.succeeded, !job.cancelRequested else {
                job.finish(step: step, ok: false)
                finishJob()
                activeSheet = .outcome(summary(for: o, exit: exit, title: exit.interrupted || job.cancelRequested ? String(localized: "Stopped") : String(localized: "Renaming had problems"),
                                               offerRescan: true, extraFirst: Array(lines.dropLast())))
                historyChanged()
                return
            }
        } else {
            lines.append(String(localized: "No names needed changing."))
        }
        job.finish(step: step, ok: true)
        step += 1

        // 4. Scan again
        job.begin(step: step)
        let ok = await runScan(library: current.root, type: .movies, noProbe: false, job: job, standalone: false)
        job.finish(step: step, ok: ok)
        finishJob()
        historyChanged()
        if cleanedUp || lastRunDir != nil { tellMediaServer(library: current.root, type: .movies) }
        if ok {
            finalSummary = lines
            screen = .success
            notify(String(localized: "Your library is tidy"), lines.joined(separator: " "))
        } else {
            showUnfinished(title: job.cancelRequested ? String(localized: "Stopped") : String(localized: "The final check scan did not finish"),
                           lines: lines + [scanProblemLine(String(localized: "The final check scan did not finish."))],
                           runDir: lastRunDir, logURL: job.logURL)
        }
    }

    private func performTVApply(_ report: LoadedReport) async {
        guard let exclude = selectionFileOrStop(selections.excludeList + selections.leaveAloneList, name: "tv exclude") else { return }
        let job = Job(kind: .fixAll, title: String(localized: "Fixing your TV shows"), steps: [String(localized: "Rename episodes and move duplicates and junk"), String(localized: "Scan again to check the result")])
        start(job)
        job.begin(step: 0)
        // Approved "Need a look" items are done too; exclude beats approve in the engine.
        let approve = TVFeatureStore.shared.writeApproveFile(for: report.reportDir, home: home)
        let exit = await run(EngineArgs.tvApply(report: report.reportDir.path, excludeFile: exclude, approveFile: approve),
                             label: "tv apply", job: job)
        job.finish(step: 0, ok: exit.succeeded)
        reportIsStale = true
        let o = outcome(from: exit, kind: .tv)
        var extra: [String] = []
        if exit.succeeded && !job.cancelRequested {
            job.begin(step: 1)
            let ok = await runScan(library: report.root, type: .tv, noProbe: false, job: job, standalone: false)
            job.finish(step: 1, ok: ok)
            if !ok { extra.append(scanProblemLine(String(localized: "The final check scan did not finish."))) }
        }
        finishJob()
        activeSheet = .outcome(summary(for: o, exit: exit, title: String(localized: "TV shows fixed"), offerRescan: reportIsStale, extraLast: extra))
        historyChanged()
        if exit.done != nil || exit.succeeded { tellMediaServer(library: report.root, type: .tv) }
        notify(String(localized: "TV shows fixed"), o.headline)
    }

    // MARK: - History & undo

    /// After a run: the History list is out of date. Reload it now when it is on
    /// screen, otherwise when History is next shown. Also called by the library tools
    /// (the TV split) and the info-file writer after their own runs.
    func historyChanged() {
        if screen == .results && section == .history {
            loadHistory()
        } else {
            historyGeneration += 1
            historyState = .idle
            // A held-back Move to Trash was for the library as it was: drop it.
            trashAwaitingHistory = nil
        }
    }

    func loadHistory() {
        historyGeneration += 1
        let generation = historyGeneration
        guard let report, let paths, !readOnly else {
            historyState = readOnly ? .failed(String(localized: "History is switched off in this test mode.")) : .idle
            return
        }
        guard report.libraryReachable else {
            historyState = .failed(String(localized: "The library folder can't be found right now. Is the drive connected?"))
            return
        }
        historyState = .loading
        let reportID = report.id
        let root = report.root
        let proc = makeProcess(EngineArgs.history(library: root), label: "history", paths: paths)
        // An older history run is not needed any more.
        historyProcess?.terminate()
        historyProcess = proc
        Task {
            let result = await Task.detached { proc.runCollecting(timeout: 60) }.value
            if self.historyProcess === proc { self.historyProcess = nil }
            // Drop an answer for an older request or for another library.
            guard generation == self.historyGeneration, self.report?.id == reportID, self.report?.root == root else { return }
            defer { self.continueTrashAfterHistory() }
            guard let exit = result.exit else {
                self.historyState = .failed(String(localized: "Media Fixer could not read the history."))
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
                    ?? (tail.contains("invalid choice") ? String(localized: "This version of the Media Fixer engine can't list past changes yet.") : String(localized: "Media Fixer could not read the history."))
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
        let job = Job(kind: .undo, title: String(localized: "Undoing: \(runInfo.kindTitle)"), steps: [])
        start(job)
        Task {
            // Each kind of run is undone by the engine module that made it.
            let exit = await run(EngineArgs.undo(runDir: runInfo.runDir, kind: runInfo.kind), label: "undo", job: job)
            self.reportIsStale = true
            self.finishJob()
            let o = self.outcome(from: exit, kind: .undo)
            self.activeSheet = .outcome(self.summary(for: o, exit: exit, title: exit.succeeded ? String(localized: "Undo finished") : String(localized: "Undo had problems"),
                                                     offerRescan: true))
            self.loadHistory()
            if exit.done != nil || exit.succeeded, let report = self.report {
                self.tellMediaServer(library: report.root, type: report.type)
            }
            self.notify(String(localized: "Undo finished"), o.headline)
        }
    }

    // MARK: - Running the engine

    private func preflightOK() -> Bool {
        if paths == nil {
            alert = AlertInfo(title: setupProblem?.errorDescription ?? String(localized: "Media Fixer is not ready"),
                              message: setupProblem?.helpText ?? String(localized: "Please wait a moment and try again."))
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
        guard let paths else { return EngineExit(status: -1, errorMessage: String(localized: "Python was not found.")) }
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
        // The outcome sheet of this run must not show an earlier run's rescan or trash status.
        mediaServer.beginRun()
        screen = .working
        activity = ProcessInfo.processInfo.beginActivity(options: [.idleSystemSleepDisabled, .userInitiated],
                                                         reason: String(localized: "Media Fixer is working on your library"))
    }

    private func finishJob() {
        job = nil
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
        if screen == .working { screen = report == nil ? .welcome : .results }
    }

    func cancelJob() {
        guard let job else { return }
        if !job.cancelRequested { job.cancelRequestedAt = Date() }
        job.cancelRequested = true
        // A scan changes nothing, so it may be stopped hard if it does not answer.
        job.process?.interrupt(escalateAfter: job.changesFiles ? nil : 8)
    }

    /// Seconds after Stop before "Stop Now" is offered.
    static let forceStopDelay: TimeInterval = 10

    /// "Stop Now": the engine did not answer Stop, so end it hard (SIGTERM).
    /// The user was warned that the file being moved right now may be left half-way.
    func forceStopJob() {
        guard let job, job.cancelRequested else { return }
        job.cancelRequestedAt = Date()
        job.process?.terminate()
    }

    /// After a fix: ask the media server (when one is set up, with auto-rescan on)
    /// to rescan the whole library. Runs in the background; the outcome sheet shows how it went.
    private func tellMediaServer(library: String, type: LibraryType) {
        guard mediaServer.shouldAutoRefresh, !library.isEmpty else { return }
        let url = URL(fileURLWithPath: library)
        Task { await mediaServer.refreshAfterFix(changedSubpaths: [], library: url, type: type) }
    }

    /// For quitting: stop a scan; refuse while files are being moved.
    func stopForQuit() -> Bool {
        if tools.isMovingFiles { return false }
        if let intake, !intake.stopForClose() { return false }
        if let job {
            if job.changesFiles { return false }
            job.process?.interrupt(escalateAfter: 2)
            _ = job.process?.waitForExit(timeout: 4)
        }
        stopReadOnlyRunsForQuit()
        return true
    }

    /// Read-only engine runs that are not a Job (the missing-episodes check and the
    /// History list) would keep running as orphaned python processes after quitting.
    private func stopReadOnlyRunsForQuit() {
        TVFeatureStore.shared.cancelMissingCheck(waitUpTo: 3)
        if let proc = historyProcess {
            proc.terminate()
            _ = proc.waitForExit(timeout: 2)
            historyProcess = nil
        }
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
                         extraFirst: [String] = [], extraLast: [String] = []) -> OutcomeSummary {
        var lines = extraFirst
        lines.append(o.headline)
        if o.interrupted { lines.append(String(localized: "It was stopped early. Everything done so far is on the undo list.")) }
        if !o.failed.isEmpty {
            lines.append(o.failed.count == 1 ? String(localized: "1 item was left where they were.")
                         : String(localized: "\(o.failed.count.formatted()) items were left where they were."))
        }
        if o.skipped > 0 {
            lines.append(o.skipped == 1 ? String(localized: "1 item was left alone because they changed since the scan.")
                         : String(localized: "\(o.skipped.formatted()) items were left alone because they changed since the scan."))
        }
        if o.unsure > 0 {
            lines.append(o.unsure == 1 ? String(localized: "1 movie kept their names because Media Fixer was not sure.")
                         : String(localized: "\(o.unsure.formatted()) movies kept their names because Media Fixer was not sure."))
        }
        if !exit.succeeded && !exit.interrupted {
            lines.append(exit.errorMessage ?? String(localized: "The engine stopped with a problem (code \(String(exit.code)))."))
        }
        lines.append(contentsOf: extraLast)
        lines.append(String(localized: "Nothing was deleted. Every change can be undone from History & Undo."))
        return OutcomeSummary(title: title, symbol: exit.succeeded ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                              ok: exit.succeeded, lines: lines, details: Array(o.failed.prefix(50)),
                              runDir: o.runDir ?? exit.done?.runDir, logURL: exit.logURL, offerRescan: offerRescan)
    }

    private func showFailure(title: String, exit: EngineExit, fallback: String) {
        var message = exit.errorMessage ?? ""
        if message.isEmpty {
            let tail = EngineProcess.logTail(exit.logURL, maxBytes: 1500)
                .split(separator: "\n").suffix(6).joined(separator: "\n")
            message = tail.isEmpty ? String(localized: "The engine stopped with code \(String(exit.code)).") : tail
        }
        alert = AlertInfo(title: title, message: message + "\n\n" + fallback, logURL: exit.logURL)
    }

    // MARK: - Helpers for the views

    func openFullReport() {
        guard let url = report?.reportHTML else { toast = String(localized: "This report has no web page."); return }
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
            toast = String(localized: "That file is not there any more.")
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
        guard canTouchFiles else { toast = String(localized: "The library folder can't be found right now."); return }
        let urls = relpaths.compactMap(absoluteURL).filter { FileManager.default.fileExists(atPath: $0.path) }
        if urls.isEmpty { toast = String(localized: "That file is not there any more."); return }
        NSWorkspace.shared.activateFileViewerSelecting(urls)
    }

    func revealSelected() { reveal(relpaths: selectedPaths) }

    func quickLook(relpaths: [String]) {
        guard canTouchFiles, let first = relpaths.compactMap(absoluteURL).first(where: { FileManager.default.fileExists(atPath: $0.path) }) else {
            toast = String(localized: "That file is not there any more."); return
        }
        quickLookURL = first
    }

    func copyPaths(_ relpaths: [String]) {
        let text = relpaths.compactMap(absoluteURL).map(\.path).joined(separator: "\n")
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    /// Why Move to Trash is not available right now (nil when it is).
    var trashUnavailableReason: String? {
        if !canTouchFiles { return String(localized: "The library folder can't be found right now.") }
        if isBusy { return busyMessage }
        // After a fix the report's paths may point at different files.
        if reportIsStale { return staleTrashMessage }
        // A reopened report: a run in History (from this or an earlier session) is newer than its scan.
        if hasRunsSinceScan { return staleTrashMessage }
        return nil
    }
    let staleTrashMessage = String(localized: "Scan again first: the library changed since this report.") // Move to Trash

    var canTrash: Bool { trashUnavailableReason == nil }

    /// True once anything ran on this library after the loaded report's scan
    /// (a fix in this session, or a run in History newer than the scan).
    var hasRunsSinceScan: Bool {
        if reportIsStale { return true }
        guard let scanned = report?.createdAt else { return false }
        return history.contains { ($0.date ?? .distantPast) > scanned }
    }

    func requestTrash(_ relpaths: [String]) {
        if let why = trashUnavailableReason { toast = why; return }
        guard let root = report?.root, !root.isEmpty else { return }
        // hasRunsSinceScan only knows the runs History has listed. On a freshly opened report
        // History is not loaded yet: read it first, then look at this request again.
        if historyState != .loaded {
            trashAwaitingHistory = relpaths
            toast = String(localized: "Checking History first…")
            if historyState != .loading { loadHistory() }
            // loadHistory did not start (no Python, the drive is gone): answer now.
            if historyState != .loading { continueTrashAfterHistory() }
            return
        }
        // Resolve now, and only to items strictly inside the library folder.
        var items: [(rel: String, url: URL)] = []
        var refused = 0
        for rel in relpaths {
            guard let url = LibraryPath.resolveOnDisk(rel, root: root) else { refused += 1; continue }
            if FileManager.default.fileExists(atPath: url.path) { items.append((rel, url)) }
        }
        guard !items.isEmpty else {
            toast = refused > 0 ? String(localized: "That item is not inside the library folder, so it was left alone.") : String(localized: "That file is not there any more.")
            return
        }
        pendingTrash = TrashRequest(root: root, items: items)
    }

    func performTrash(_ req: TrashRequest) {
        pendingTrash = nil
        // Check again: the report or the library may have changed while the alert was up.
        guard canTrash, report?.root == req.root else {
            toast = trashUnavailableReason ?? String(localized: "The library changed. Nothing was moved to the Trash.")
            return
        }
        var done = 0, failed = 0, changed = 0
        let index = report?.movies
        for (rel, url) in req.items {
            guard LibraryPath.resolveOnDisk(rel, root: req.root) == url else { failed += 1; continue }
            // The videos must still be the ones the scan saw (same size and date).
            if let index, Self.changedSinceScan(rel, root: req.root, index: index) { changed += 1; continue }
            do {
                try FileManager.default.trashItem(at: url, resultingItemURL: nil)
                trashed.insert(rel); done += 1
            } catch { failed += 1 }
        }
        if done > 0 { reportIsStale = true }
        if changed > 0 {
            toast = changed == 1
                ? String(localized: "Moved \(String(done)) to the Trash; 1 changed since the scan and was left alone. Scan again first.")
                : String(localized: "Moved \(String(done)) to the Trash; \(String(changed)) changed since the scan and were left alone. Scan again first.")
            return
        }
        toast = failed == 0
            ? (done == 1 ? String(localized: "Moved 1 item to the Trash. Scan again to refresh the lists.")
               : String(localized: "Moved \(String(done)) items to the Trash. Scan again to refresh the lists."))
            : String(localized: "Moved \(String(done)) to the Trash; \(String(failed)) could not be moved.")
    }

    /// History has loaded (or failed) after a Move to Trash request was held back for it.
    private func continueTrashAfterHistory() {
        guard let rels = trashAwaitingHistory else { return }
        trashAwaitingHistory = nil
        if historyState == .loaded {
            requestTrash(rels)
        } else {
            toast = String(localized: "History could not be read, so nothing was moved to the Trash. Open History & Undo to see why.")
        }
    }

    /// True when a video the scan saw under `rel` (the file itself, or the videos of the
    /// movie whose folder `rel` is) is gone or has a different size or date now.
    /// Paths the scan does not know are left to the other checks.
    nonisolated static func changedSinceScan(_ rel: String, root: String, index: LibraryIndex) -> Bool {
        let scan = index.plan.scan
        var expected: [FileEntry] = []
        for u in scan.units {
            if u.id == rel || (!u.folderRelpath.isEmpty && (u.folderRelpath == rel || u.folderRelpath.hasPrefix(rel + "/"))) {
                expected.append(contentsOf: u.videos)
                continue
            }
            for group in [u.videos, u.samples, u.extras, u.subtitles, u.artwork, u.nfos, u.junk, u.system, u.other] {
                expected.append(contentsOf: group.filter { $0.relpath == rel })
            }
        }
        expected.append(contentsOf: (scan.looseFiles + scan.partialDownloads).filter { $0.relpath == rel })
        let rootURL = URL(fileURLWithPath: root)
        for f in expected where !f.relpath.isEmpty {
            let url = rootURL.appendingPathComponent(f.relpath)
            guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path) else { return true }
            if f.size >= 0, let size = (attrs[.size] as? NSNumber)?.int64Value, size != f.size { return true }
            if f.mtime > 0, let date = attrs[.modificationDate] as? Date,
               abs(date.timeIntervalSince1970 - f.mtime) > 2 { return true }
        }
        return false
    }

    func isTrashed(_ rel: String) -> Bool { trashed.contains(rel) }

    func revealHolding(_ runDir: String?) {
        let path = runDir ?? report?.holdingDir ?? ""
        guard !path.isEmpty else { return }
        let url = URL(fileURLWithPath: path)
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else {
            toast = String(localized: "The holding folder is not there (yet).")
        }
    }

    func openLog(_ url: URL?) {
        guard let url else { return }
        NSWorkspace.shared.open(url)
    }

    /// Re-checks once (off the main thread, debounced) whether the library drive is connected.
    @ObservationIgnored private var reachabilityTask: Task<Void, Never>?
    @ObservationIgnored private var lastReachabilityCheck = Date.distantPast

    func refreshReachabilitySoon() {
        guard report != nil else { return }
        reachabilityTask?.cancel()
        reachabilityTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 400_000_000)
            guard !Task.isCancelled, let self, let report = self.report else { return }
            // At most once every few seconds (switching apps quickly fires this often).
            guard Date().timeIntervalSince(self.lastReachabilityCheck) > 3 else { return }
            self.lastReachabilityCheck = Date()
            await report.refreshReachabilityInBackground()
        }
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
