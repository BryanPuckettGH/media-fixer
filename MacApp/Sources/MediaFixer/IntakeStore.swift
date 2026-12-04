import AppKit
import Foundation
import PlexFixerKit
import SwiftUI

/// "Add New Downloads": the state behind IntakeSheet, and its engine runs
/// (`python3 -B -m plexfixer.intake scan / apply / undo`).
///
/// Like AppModel, Swift never moves a file itself: the engine does every
/// change, keeps an undo list and deletes nothing. The downloads folder is
/// remembered in UserDefaults ("intake.downloadsFolder"). The new-downloads
/// check is one quick look when asked (on launch / when the app becomes
/// active): there is no watcher, timer, daemon or launchd agent.
@MainActor
@Observable
final class IntakeStore {
    enum Phase: Equatable {
        case idle               // nothing looked at yet
        case scanning
        case ready              // a plan is shown
        case applying
        case finished           // the outcome is shown
        case undoing
        case failed(String)
    }

    static let downloadsKey = "intake.downloadsFolder"

    // Where things are
    let home: URL
    let paths: EnginePaths?
    let ffprobePath: String?
    let readOnly: Bool
    @ObservationIgnored private let baseEnvironment: [String: String]
    @ObservationIgnored private let defaults: UserDefaults

    /// The movie library new downloads go into.
    var libraryFolder: String?

    @ObservationIgnored @AppStorage(IntakeStore.downloadsKey) private var storedDownloads: String = ""

    /// The folder finished downloads arrive in (remembered between launches).
    var downloadsFolder: String {
        get {
            access(keyPath: \.downloadsFolder)
            return storedDownloads
        }
        set {
            withMutation(keyPath: \.downloadsFolder) { storedDownloads = newValue }
        }
    }

    // Progress and results
    var phase: Phase = .idle
    var progressTitle = ""
    var progressMessage: String?
    var progressDone = 0
    var progressTotal = 0
    var plan: IntakePlan?
    var reportDir: URL?
    /// Ticked item ids (starts as the "auto" ones).
    var chosen: Set<String> = []
    var result: IntakeResult?
    var resultRunDir: String?
    var undoDone = false
    var lastLogURL: URL?
    /// The quick check: how many new downloads are waiting (nil = not looked).
    var newItemCount: Int?

    @ObservationIgnored private var process: EngineProcess?

    /// Set once an Add or an undo ran and may have changed the library (it finished, it
    /// has a run folder, or it stopped part-way). Stays set after "Look Again" or a
    /// failure, so closing the sheet still marks the loaded report out of date.
    private(set) var changedLibrary = false
    /// The library the last Add / undo changed.
    private(set) var changedLibraryFolder: String?

    /// Set by AppModel: true while a main-window job (started from the menu bar while the
    /// sheet is open) or a TV split is running. Scan and Add refuse to start then.
    @ObservationIgnored var isBlocked: () -> Bool = { false }
    static let blockedMessage = String(localized: "Media Fixer is busy with another job. Wait for it to finish, then try again.")
    /// A short note shown in the sheet (for example why Add did not start).
    var notice: String?

    /// - Parameters:
    ///   - home: the app's data folder (AppModel.home)
    ///   - paths: AppModel.paths (nil = the engine was not found; every run then fails politely)
    ///   - ffprobePath: AppModel.ffprobePath
    ///   - library: the movie library to add to (AppModel.chosenFolder?.path)
    ///   - readOnly: AppModel.readOnly (PLEXFIXER_APP_READONLY=1 never changes files)
    init(home: URL, paths: EnginePaths?, ffprobePath: String?, library: String?, readOnly: Bool = false,
         environment: [String: String] = ProcessInfo.processInfo.environment,
         defaults: UserDefaults = .standard) {
        self.home = home
        self.paths = paths
        self.ffprobePath = ffprobePath
        self.libraryFolder = library
        self.readOnly = readOnly
        self.baseEnvironment = environment
        self.defaults = defaults
        _storedDownloads = AppStorage(wrappedValue: "", IntakeStore.downloadsKey, store: defaults)
    }

    var isBusy: Bool { phase == .scanning || phase == .applying || phase == .undoing }
    var hasDownloadsFolder: Bool { !downloadsFolder.isEmpty }

    var canScan: Bool {
        !isBusy && !isBlocked() && paths != nil && hasDownloadsFolder && !(libraryFolder ?? "").isEmpty
    }

    /// Refuses (with a note in the sheet) while another job runs. True when blocked.
    private func refuseIfBlocked() -> Bool {
        guard isBlocked() else { return false }
        notice = Self.blockedMessage
        return true
    }

    /// An Add or undo has ended: did it (maybe) change the library?
    /// Only a run that never got going (status -1: Python did not start; no done event,
    /// nothing moved) leaves the flag alone. A run that finished, stopped part-way or
    /// failed half-way may have moved movies, so it sets the flag.
    private func noteLibraryChange(_ exit: EngineExit, moved: Int = 0, library: String?) {
        if exit.done != nil || moved > 0 || exit.status != -1 {
            changedLibrary = true
            if let library { changedLibraryFolder = library }
        }
    }

    var progressFraction: Double? {
        progressTotal > 0 ? min(1, Double(progressDone) / Double(progressTotal)) : nil
    }

    // MARK: - Choosing folders

    func chooseDownloadsFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = String(localized: "Choose")
        panel.message = String(localized: "Choose the folder your finished movie downloads arrive in.")
        if hasDownloadsFolder { panel.directoryURL = URL(fileURLWithPath: downloadsFolder) }
        if panel.runModal() == .OK, let url = panel.url { setDownloadsFolder(url) }
    }

    func setDownloadsFolder(_ url: URL) {
        downloadsFolder = url.standardizedFileURL.path
        plan = nil
        result = nil
        phase = .idle
        refreshNewItemCount()
    }

    func chooseLibraryFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = String(localized: "Choose")
        panel.message = String(localized: "Choose your Movies folder (the one that holds all the movie folders).")
        if panel.runModal() == .OK, let url = panel.url {
            libraryFolder = url.standardizedFileURL.path
            plan = nil
            phase = .idle
        }
    }

    // MARK: - The quick check (no watcher)

    /// Counts the new downloads once, off the main thread. Call it on launch or
    /// when the app becomes active; it never keeps watching.
    func refreshNewItemCount() {
        guard hasDownloadsFolder else { newItemCount = nil; return }
        let folder = URL(fileURLWithPath: downloadsFolder)
        Task {
            let n = await Task.detached(priority: .utility) { IntakeInbox.countNewItems(in: folder) }.value
            self.newItemCount = n
        }
    }

    // MARK: - Scan

    func scan(noProbe: Bool = false) {
        if refuseIfBlocked() { return }
        guard canScan, let library = libraryFolder else { return }
        notice = nil
        let out = home.appendingPathComponent("reports")
            .appendingPathComponent("\(DateParsing.folderStamp()) intake")
        let options = ScanOptions(defaults: defaults)
        let args = EngineArgs.intakeScan(downloads: downloadsFolder, library: library, out: out.path,
                                         options: options, ffprobe: ffprobePath, noProbe: noProbe)
        plan = nil
        result = nil
        undoDone = false
        phase = .scanning
        progressTitle = String(localized: "Looking at your downloads")
        run(args, label: "intake scan") { [weak self] exit in
            guard let self else { return }
            if exit.interrupted { self.phase = .idle; return }
            guard exit.succeeded else {
                self.phase = .failed(self.message(for: exit, fallback: String(localized: "The downloads could not be looked at.")))
                return
            }
            let dir = exit.done?.reportDir.map { URL(fileURLWithPath: $0) } ?? out
            do {
                let loaded = try IntakePlan.load(dir)
                self.reportDir = dir
                self.plan = loaded
                self.chosen = loaded.defaultChoice
                self.phase = .ready
            } catch {
                self.phase = .failed("The plan could not be read: \(error.localizedDescription)")
            }
        }
    }

    // MARK: - Ticks

    func isChosen(_ item: IntakeItem) -> Bool { item.canMove && chosen.contains(item.id) }

    func setChosen(_ item: IntakeItem, _ on: Bool) {
        guard item.canMove else { return }
        if on { chosen.insert(item.id) } else { chosen.remove(item.id) }
    }

    var chosenItems: [IntakeItem] { plan?.items.filter { isChosen($0) } ?? [] }
    var chosenBytes: Int64 { plan?.bytes(for: chosen) ?? 0 }

    // MARK: - Apply

    func apply() {
        guard let plan, let reportDir, !isBusy, !chosenItems.isEmpty else { return }
        if refuseIfBlocked() { return }
        notice = nil
        guard !readOnly else {
            phase = .failed("Media Fixer is in read-only mode (PLEXFIXER_APP_READONLY), so nothing was added.")
            return
        }
        let lists = plan.lists(for: chosen)
        let includeFile: URL?
        let excludeFile: URL?
        do {
            includeFile = try Selections.writeList(lists.include, named: "intake include", in: reportDir)
            excludeFile = try Selections.writeList(lists.exclude, named: "intake exclude", in: reportDir)
        } catch {
            phase = .failed("Your choices could not be saved: \(error.localizedDescription)")
            return
        }
        let args = EngineArgs.intakeApply(report: reportDir.path, yes: true,
                                          includeFile: includeFile?.path, excludeFile: excludeFile?.path)
        phase = .applying
        progressTitle = plan.differentDrives ? String(localized: "Copying movies into your library") : String(localized: "Adding movies to your library")
        let library = plan.library.isEmpty ? libraryFolder : plan.library
        run(args, label: "intake apply") { [weak self] exit in
            guard let self else { return }
            let loaded = exit.done?.result.flatMap { try? IntakeResult.load(URL(fileURLWithPath: $0)) }
            self.noteLibraryChange(exit, moved: loaded?.added.count ?? 0, library: library)
            if let path = exit.done?.result, let r = try? IntakeResult.load(URL(fileURLWithPath: path)) {
                self.result = r
                self.resultRunDir = r.runDir ?? exit.done?.runDir
                self.phase = .finished
                self.refreshNewItemCount()
            } else if exit.succeeded || exit.interrupted {
                self.result = nil
                self.resultRunDir = exit.done?.runDir
                self.phase = .finished
            } else {
                self.phase = .failed(self.message(for: exit, fallback: String(localized: "The movies could not be added.")))
            }
        }
    }

    // MARK: - Undo

    func undoLastRun() {
        guard let runDir = resultRunDir, !isBusy, !readOnly else { return }
        if refuseIfBlocked() { return }
        notice = nil
        phase = .undoing
        progressTitle = String(localized: "Putting the downloads back")
        let library = plan?.library.isEmpty == false ? plan?.library : libraryFolder
        run(EngineArgs.intakeUndo(runDir: runDir), label: "intake undo") { [weak self] exit in
            guard let self else { return }
            self.noteLibraryChange(exit, library: library)
            if exit.succeeded {
                self.undoDone = true
                self.phase = .finished
                self.refreshNewItemCount()
            } else {
                self.phase = .failed(self.message(for: exit, fallback: String(localized: "The run could not be undone.")))
            }
        }
    }

    // MARK: - Stop

    /// A scan changes nothing, so it may be stopped hard; apply/undo stop between
    /// two movies (or in the middle of a copy, which the engine puts back).
    func cancel() {
        guard let process else { return }
        process.interrupt(escalateAfter: phase == .scanning ? 8 : nil)
    }

    /// For closing the sheet or quitting: stop a scan, refuse while files move.
    func stopForClose() -> Bool {
        guard isBusy else { return true }
        if phase != .scanning { return false }
        process?.interrupt(escalateAfter: 2)
        _ = process?.waitForExit(timeout: 4)
        return true
    }

    func reset() {
        guard !isBusy else { return }
        plan = nil
        result = nil
        phase = .idle
    }

    func revealRunFolder() {
        guard let runDir = resultRunDir else { return }
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: runDir)])
    }

    func reveal(_ path: String) {
        guard !path.isEmpty, FileManager.default.fileExists(atPath: path) else { return }
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
    }

    // MARK: - Engine runs

    private func run(_ args: [String], label: String, onExit: @escaping (EngineExit) -> Void) {
        guard let paths else {
            phase = .failed(String(localized: "Media Fixer's engine (Python) was not found. Open Settings to fix it."))
            return
        }
        progressMessage = nil
        progressDone = 0
        progressTotal = 0
        let log = home.appendingPathComponent("logs").appendingPathComponent("\(DateParsing.folderStamp()) \(label).log")
        let proc = EngineProcess(executable: paths.python, arguments: args,
                                 environment: EngineLocator.environment(engineDir: paths.engineDir, home: home,
                                                                        base: baseEnvironment),
                                 logURL: log, workingDirectory: home)
        process = proc
        lastLogURL = log
        do {
            try proc.start(onEvent: { [weak self] ev in
                MainActor.assumeIsolated { self?.handle(ev) }
            }, onExit: { [weak self] exit in
                MainActor.assumeIsolated {
                    self?.process = nil
                    onExit(exit)
                }
            })
        } catch {
            process = nil
            phase = .failed("Python could not be started: \(error.localizedDescription)")
        }
    }

    private func handle(_ event: EngineEvent) {
        switch event {
        case .phase(let p, let message):
            progressTitle = message ?? PhaseNames.title(for: p)
            progressDone = 0
            progressTotal = 0
        case .progress(_, let done, let total, let message):
            progressDone = done
            progressTotal = total
            if let message, !message.isEmpty { progressMessage = message }
        case .log(_, let message):
            progressMessage = message
        default:
            break
        }
    }

    private func message(for exit: EngineExit, fallback: String) -> String {
        if let m = exit.errorMessage, !m.isEmpty { return m }
        let tail = EngineProcess.logTail(exit.logURL, maxBytes: 800).trimmingCharacters(in: .whitespacesAndNewlines)
        return tail.isEmpty ? fallback : fallback + "\n\n" + tail
    }
}
