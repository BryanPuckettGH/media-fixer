import AppKit
import Foundation
import PlexFixerKit
import SwiftUI

/// Runs `plexfixer.nfo_write` (Write Info Files) for the loaded movie report.
///
/// Self-contained on purpose: it builds its own EngineProcess (AppModel's runner is
/// private) and only touches AppModel's public state: `job` (so the app shows it as
/// busy and refuses to quit mid-run), `screen`, `reportIsStale`, `activeSheet` and
/// `historyState`. Swift never writes a library file itself; the engine does.
@MainActor
@Observable
final class NfoStore {
    static let shared = NfoStore()

    private(set) var isRunning = false
    private(set) var lastSummary: NfoRunSummary?
    private(set) var lastRunDir: String?
    @ObservationIgnored private var activity: NSObjectProtocol?

    /// The report's own target when it reads .nfo files (Kodi, Jellyfin, Emby), else nil.
    func target(_ model: AppModel) -> MediaTarget? {
        guard let plan = model.report?.movies?.plan else { return nil }
        return EngineArgs.nfoTarget(planSettings: plan.settings)
    }

    /// Movies report, a Kodi / Jellyfin / Emby target, the library reachable and nothing running.
    func canWrite(_ model: AppModel) -> Bool {
        guard let report = model.report, report.type == .movies, report.libraryReachable,
              model.paths != nil, !model.readOnly, !model.isBusy, !isRunning,
              // Not while "Add New Downloads" is open: it may scan or add at the same time.
              model.intake == nil else { return false }
        return target(model) != nil
    }

    /// Shows the confirm sheet (on the main window), then runs.
    func requestWrite(_ model: AppModel) {
        guard canWrite(model), let target = target(model) else {
            if model.report?.type == .movies, target(model) == nil {
                model.toast = String(localized: "Info files (.nfo) are only for Kodi, Jellyfin and Emby. Plex doesn't use them.")
            }
            return
        }
        let alert = NSAlert()
        alert.messageText = String(localized: "Write info files for \(target.title)?")
        alert.informativeText = """
            Media Fixer adds a small .nfo file next to each movie that has an IMDb or TMDB id, \
            so \(target.title) always matches the right movie (remakes and foreign titles too).

            It only adds new files. It never changes, renames or replaces anything, and movies \
            that already have an .nfo are left alone. You can undo it from History & Undo.
            """
        alert.addButton(withTitle: String(localized: "Write Info Files"))
        alert.addButton(withTitle: String(localized: "Cancel"))
        alert.icon = NSImage(systemSymbolName: "doc.badge.plus", accessibilityDescription: nil)
        let run: (NSApplication.ModalResponse) -> Void = { [weak self] response in
            guard response == .alertFirstButtonReturn else { return }
            Task { @MainActor in await self?.perform(model, target: target) }
        }
        if let window = NSApp.keyWindow ?? NSApp.mainWindow ?? NSApp.windows.first(where: { $0.isVisible }) {
            alert.beginSheetModal(for: window, completionHandler: run)
        } else {
            run(alert.runModal())
        }
    }

    /// Runs the engine with --yes and shows the outcome.
    func perform(_ model: AppModel, target: MediaTarget) async {
        guard canWrite(model), let report = model.report, let paths = model.paths else { return }
        isRunning = true
        // The outcome sheet must not show an earlier run's media-server status.
        model.mediaServer.beginRun()
        let job = Job(kind: .artwork, title: String(localized: "Writing info files (.nfo)"),
                      steps: [String(localized: "Add .nfo files for \(target.title)")])
        model.job = job
        model.screen = .working
        activity = ProcessInfo.processInfo.beginActivity(options: [.idleSystemSleepDisabled, .userInitiated],
                                                         reason: String(localized: "Media Fixer is adding info files"))
        job.begin(step: 0)
        let exit = await Self.run(EngineArgs.nfoWrite(report: report.reportDir.path, target: target),
                                  paths: paths, home: model.home, base: model.environment, job: job)
        job.finish(step: 0, ok: exit.succeeded)

        // Same clean-up as AppModel.finishJob (which is private).
        model.job = nil
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
        if model.screen == .working { model.screen = model.report == nil ? .welcome : .results }
        isRunning = false

        let summary = NfoRunSummary(summary: exit.done?.summary ?? [:], interrupted: exit.interrupted)
        lastSummary = summary
        lastRunDir = exit.done?.runDir
        if summary.created > 0 { model.reportIsStale = true }
        var lines = summary.lines
        if !exit.succeeded && !exit.interrupted {
            lines.insert(exit.errorMessage ?? String(localized: "The engine stopped with a problem (code \(String(exit.code)))."), at: 1)
        }
        model.activeSheet = .outcome(OutcomeSummary(
            title: exit.succeeded ? String(localized: "Info files written") : String(localized: "Writing info files had problems"),
            symbol: exit.succeeded ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
            ok: exit.succeeded, lines: lines, runDir: exit.done?.runDir,
            logURL: exit.logURL, offerRescan: false))
        // History & Undo is out of date (reloaded now when it is on screen).
        model.historyChanged()
    }

    /// One engine run with its own log file in <home>/logs.
    private static func run(_ args: [String], paths: EnginePaths, home: URL, base: [String: String],
                            job: Job) async -> EngineExit {
        let log = home.appendingPathComponent("logs").appendingPathComponent("\(DateParsing.folderStamp()) nfo.log")
        let proc = EngineProcess(executable: paths.python, arguments: args,
                                 environment: EngineLocator.environment(engineDir: paths.engineDir, home: home, base: base),
                                 logURL: log, workingDirectory: home)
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
}
