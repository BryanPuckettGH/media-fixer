import AppKit
import PlexFixerKit
import SwiftUI

@main
struct MediaFixerApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var model = AppModel()

    var body: some Scene {
        WindowGroup("Media Fixer", id: "main") {
            ContentView()
                .environment(model)
                .environment(model.tools)
                .frame(minWidth: 1000, minHeight: 680)
                .splitSheet(store: model.tools)
                .sheet(isPresented: Binding(get: { model.intake != nil }, set: { if !$0 { model.closeIntake() } })) {
                    if let store = model.intake { IntakeSheet(store: store) }
                }
                .onAppear { delegate.model = model }
        }
        .defaultSize(width: 1240, height: 820)
        .windowToolbarStyle(.unified)
        .commands {
            AppCommands(model: model)
            UpdateCommands(model: model)
            NfoCommands(model: model)
        }

        Settings {
            SettingsView()
                .environment(model)
        }

        Window("About Media Fixer", id: "about") {
            AboutView()
        }
        .windowResizability(.contentSize)
        .defaultPosition(.center)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var model: AppModel?
    private var pendingOpen: [URL] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        // A plain SwiftPM build has no Info.plist: make it a normal app with a Dock icon.
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { [weak self] in self?.runDebugHooks() }
        // Once a day at most, never while the engine runs (checkIfDue skips itself under the test hooks).
        Task { @MainActor [weak self] in
            for _ in 0..<100 {
                if let m = self?.model, !m.checkingSetup { break }
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            guard let m = self?.model, !m.isBusy else { return }
            UpdateChecker.shared.checkIfDue()
        }
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        // Re-check whether the library drive is connected: never on every redraw,
        // never on the main thread (a sleeping network drive can take seconds), debounced.
        Task { @MainActor in self.model?.refreshReachabilitySoon() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let model else { return .terminateNow }
        let ok = MainActor.assumeIsolated { model.stopForQuit() }
        if ok { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = String(localized: "Media Fixer is still changing your library")
        alert.informativeText = String(localized: "Wait until it has finished, or press Stop first. It stops safely between two files and keeps its undo list.")
        alert.addButton(withTitle: String(localized: "OK"))
        alert.runModal()
        return .terminateCancel
    }

    /// A folder dropped on the Dock icon (needs the folder document type in Info.plist).
    func application(_ application: NSApplication, open urls: [URL]) {
        guard let url = urls.first else { return }
        Task { @MainActor in
            guard let model = self.model else { return }
            // Never switch libraries under a running job.
            guard !model.isBusy else { model.toast = model.busyMessage; return }
            var isDir: ObjCBool = false
            FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir)
            if url.lastPathComponent.hasSuffix(".json") || FileManager.default.fileExists(atPath: url.appendingPathComponent("plan.json").path)
                || FileManager.default.fileExists(atPath: url.appendingPathComponent("tv-plan.json").path) {
                await model.openReport(at: url)
            } else if isDir.boolValue {
                model.setChosenFolder(url)
            }
        }
    }

    /// Test hooks (environment variables), used by the smoke tests:
    ///   PLEXFIXER_APP_OPEN_REPORT=<report folder>   open it on launch
    ///   PLEXFIXER_APP_SECTION=<overview|duplicates|rename|...>
    ///   PLEXFIXER_APP_SEARCH=<text>
    ///   PLEXFIXER_APP_SCAN=<library folder> [PLEXFIXER_APP_SCAN_TYPE=tv]
    ///   PLEXFIXER_APP_WINDOW_FILE=<file>            write the window number there
    ///   PLEXFIXER_APP_SHOW=<settings|about|setup|confirm-cleanup|confirm-tidy|confirm-fixAll|show-intake|show-split>
    private func runDebugHooks() {
        let env = ProcessInfo.processInfo.environment
        Task { @MainActor in
            guard let model = self.model else { return }
            if let dir = env["PLEXFIXER_APP_OPEN_REPORT"], !dir.isEmpty {
                await model.openReport(at: URL(fileURLWithPath: dir))
            }
            if let s = env["PLEXFIXER_APP_SECTION"], let sec = ResultSection(rawValue: s) { model.section = sec }
            if let q = env["PLEXFIXER_APP_SEARCH"] { model.search = q }
            if let lib = env["PLEXFIXER_APP_SCAN"], !lib.isEmpty {
                while model.checkingSetup { try? await Task.sleep(nanoseconds: 100_000_000) }
                model.setChosenFolder(URL(fileURLWithPath: lib), type: env["PLEXFIXER_APP_SCAN_TYPE"] == "tv" ? .tv : .movies)
                model.startScan(folder: lib, type: env["PLEXFIXER_APP_SCAN_TYPE"] == "tv" ? .tv : .movies,
                                noProbe: env["PLEXFIXER_APP_SCAN_NOPROBE"] == "1")
                if let dir = env["PLEXFIXER_APP_SNAPSHOT_DIR"], env["PLEXFIXER_APP_SNAPSHOT_PROGRESS"] == "1" {
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
                    Self.snapshot(to: dir, name: "scan-progress")
                }
                #if DEBUG
                if env["PLEXFIXER_APP_CANCEL_SCAN"] == "1" {
                    model.cancelJob()
                    try? await Task.sleep(nanoseconds: 300_000_000)
                    if let dir = env["PLEXFIXER_APP_SNAPSHOT_DIR"] { Self.snapshot(to: dir, name: "scan-stopping") }
                }
                #endif
                for _ in 0..<30 where model.job == nil { try? await Task.sleep(nanoseconds: 100_000_000) }
                await Self.waitIdle(model, seconds: 240)
            }
            // PLEXFIXER_APP_AUTOFIX=cleanup|tidy|fixAll, then optionally PLEXFIXER_APP_AUTOUNDO=1:
            // only in test mode (PLEXFIXER_HOME set) and only for a library under /tmp.
            let testLibrary: Bool = {
                guard env["PLEXFIXER_HOME"] != nil, let root = model.report?.root else { return false }
                return root.hasPrefix("/private/tmp/") || root.hasPrefix("/tmp/")
            }()
            #if DEBUG
            if let fix = env["PLEXFIXER_APP_AUTOFIX"], let kind = FixKind(rawValue: fix), testLibrary {
                model.performFix(kind)
                for _ in 0..<30 where model.job == nil { try? await Task.sleep(nanoseconds: 100_000_000) }
                await Self.waitIdle(model, seconds: 600)
                if let dir = env["PLEXFIXER_APP_SNAPSHOT_DIR"] {
                    try? await Task.sleep(nanoseconds: 800_000_000)
                    Self.snapshot(to: dir, name: "after-\(fix)")
                }
            }
            if env["PLEXFIXER_APP_AUTOUNDO"] == "1", testLibrary {
                model.activeSheet = nil
                model.screen = .results
                model.section = .history
                model.loadHistory()
                for _ in 0..<600 where model.historyState == .loading { try? await Task.sleep(nanoseconds: 100_000_000) }
                if let dir = env["PLEXFIXER_APP_SNAPSHOT_DIR"] {
                    try? await Task.sleep(nanoseconds: 600_000_000)
                    Self.snapshot(to: dir, name: "history")
                }
                // Undo newest first, every run that is not undone yet.
                for run in model.history where !run.undone {
                    model.performUndo(run)
                    for _ in 0..<30 where model.job == nil { try? await Task.sleep(nanoseconds: 100_000_000) }
                    await Self.waitIdle(model, seconds: 300)
                }
                model.activeSheet = nil
                model.loadHistory()
                for _ in 0..<600 where model.historyState == .loading { try? await Task.sleep(nanoseconds: 100_000_000) }
                if let dir = env["PLEXFIXER_APP_SNAPSHOT_DIR"] {
                    try? await Task.sleep(nanoseconds: 600_000_000)
                    Self.snapshot(to: dir, name: "history-after-undo")
                }
            }
            #endif
            switch env["PLEXFIXER_APP_SHOW"] {
            case "settings":
                // sendAction(showSettingsWindow:) does nothing on macOS 14+: use SwiftUI's openSettings.
                if let open = model.openSettingsAction { open() } else { NSApp.sendAction(Selector(("showSettingsWindow:")), to: nil, from: nil) }
            case "confirm-cleanup": model.activeSheet = .confirm(.cleanup)
            case "confirm-tidy": model.activeSheet = .confirm(.tidy)
            case "confirm-fixAll": model.activeSheet = .confirm(.fixAll)
            case "ffprobe": model.activeSheet = .ffprobeMissing(library: "/Volumes/Movies", type: .movies)
            case "setup": model.activeSheet = .setup
            case "about": model.openWindowAction?("about")
            case "show-intake", "intake": model.openIntake()
            case "show-split", "split": model.tools.openSplit()
            case "welcome-folder":
                model.setChosenFolder(URL(fileURLWithPath: env["PLEXFIXER_APP_CHOSEN"] ?? NSHomeDirectory() + "/Movies"))
            default: break
            }
            if let file = env["PLEXFIXER_APP_WINDOW_FILE"], !file.isEmpty {
                try? await Task.sleep(nanoseconds: 1_500_000_000)
                let numbers = NSApp.windows.filter { $0.isVisible }.map { "\($0.windowNumber) \($0.title)" }
                try? numbers.joined(separator: "\n").write(toFile: file, atomically: true, encoding: .utf8)
            }
            // PLEXFIXER_APP_SNAPSHOT_DIR=<dir> [PLEXFIXER_APP_SNAPSHOT_SECTIONS=overview,duplicates,...]
            // The app draws its own windows into PNGs (no screen-recording permission needed), then quits.
            if let dir = env["PLEXFIXER_APP_SNAPSHOT_DIR"], !dir.isEmpty {
                try? await Task.sleep(nanoseconds: 1_200_000_000)
                let sections = (env["PLEXFIXER_APP_SNAPSHOT_SECTIONS"] ?? "")
                    .split(separator: ",").compactMap { ResultSection(rawValue: String($0)) }
                if sections.isEmpty {
                    Self.snapshot(to: dir, name: env["PLEXFIXER_APP_SNAPSHOT_NAME"] ?? "window")
                } else {
                    for sec in sections {
                        model.section = sec
                        try? await Task.sleep(nanoseconds: 900_000_000)
                        Self.snapshot(to: dir, name: sec.rawValue)
                    }
                }
                if env["PLEXFIXER_APP_KEEP_OPEN"] != "1" {
                    model.activeSheet = nil
                    for w in NSApp.windows { if let sheet = w.attachedSheet { w.endSheet(sheet) } }
                    try? await Task.sleep(nanoseconds: 400_000_000)
                    NSApp.terminate(nil)
                    exit(0)
                }
            }
        }
    }

    /// Waits (bounded) until no engine job is running.
    @MainActor
    static func waitIdle(_ model: AppModel, seconds: Int) async {
        for _ in 0..<(seconds * 10) {
            if model.job == nil && !model.loadingReport { return }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    /// Draws every visible window into <dir>/<name>[-n].png.
    @MainActor
    static func snapshot(to dir: String, name: String) {
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let windows = NSApp.windows.filter { $0.isVisible && $0.contentView != nil }
        for (i, window) in windows.enumerated() {
            // The frame view includes the title bar and toolbar.
            guard let view = window.contentView?.superview ?? window.contentView else { continue }
            let bounds = view.bounds
            guard let rep = view.bitmapImageRepForCachingDisplay(in: bounds) else { continue }
            view.cacheDisplay(in: bounds, to: rep)
            guard let png = rep.representation(using: .png, properties: [:]) else { continue }
            let file = windows.count == 1 || i == 0 ? "\(name).png" : "\(name)-\(i).png"
            try? png.write(to: URL(fileURLWithPath: dir).appendingPathComponent(file))
        }
    }
}

struct AppCommands: Commands {
    let model: AppModel
    @Environment(\.openWindow) private var openWindow

    var body: some Commands {
        CommandGroup(replacing: .appInfo) {
            Button("About Media Fixer") { openWindow(id: "about") }
        }
        CommandGroup(replacing: .newItem) {
            Button("Choose Library Folder…") { model.chooseFolder() }
                .keyboardShortcut("o")
                .disabled(model.isBusy)
            Button("Open a Previous Report…") { model.openPreviousReport() }
                .keyboardShortcut("o", modifiers: [.command, .shift])
                .disabled(model.isBusy)
            Button("Add New Downloads…") { model.openIntake() }
                .keyboardShortcut("d", modifiers: [.command, .shift])
                .disabled(model.isBusy || model.intake != nil)
            Divider()
            Button("Start Over") { model.goHome() }
                .keyboardShortcut("n", modifiers: [.command, .shift])
                .disabled(model.isBusy)
        }
        CommandMenu("Library") {
            Button("Scan Again") { model.startScan() }
                .keyboardShortcut("r")
                .disabled(model.isBusy || model.report == nil || model.readOnly || model.intake != nil)
            Divider()
            Button("Remove Duplicates…") { model.requestFix(.duplicates) }
                .disabled(model.report?.type != .movies || model.readiness(for: .duplicates) != .ok)
            Button("Download Missing Artwork…") { model.requestFix(.artwork) }
                .disabled(model.report?.type != .movies || model.readiness(for: .artwork) != .ok)
            Button("Clean Up…") { model.requestFix(.cleanup) }
                .keyboardShortcut("k", modifiers: [.command, .shift])
                .disabled(model.report?.type != .movies || model.readiness(for: .cleanup) != .ok)
            Button("Rename & Organize…") { model.requestFix(.tidy) }
                .keyboardShortcut("t", modifiers: [.command, .shift])
                .disabled(model.report?.type != .movies || model.readiness(for: .tidy) != .ok)
            Button("Fix Everything…") { model.requestFix(.fixAll) }
                .keyboardShortcut("f", modifiers: [.command, .shift])
                .disabled(model.readiness(for: .fixAll) != .ok)
            Divider()
            Button("History & Undo") { model.section = .history; model.screen = model.report == nil ? model.screen : .results }
                .keyboardShortcut("y")
                .disabled(model.report == nil)
            Button("Open Full Report") { model.openFullReport() }
                .keyboardShortcut("b", modifiers: [.command, .shift])
                .disabled(model.report?.reportHTML == nil)
            Button("Show Library in Finder") { model.showLibraryInFinder() }
                .keyboardShortcut("f", modifiers: [.command, .option])
                .disabled(model.report == nil)
            Button("Show Selected in Finder") { model.revealSelected() }
                .keyboardShortcut("r", modifiers: [.command, .shift])
                .disabled(model.selectedPaths.isEmpty)
            Button("Show Data Folder in Finder") {
                NSWorkspace.shared.activateFileViewerSelecting([model.home])
            }
        }
        CommandGroup(after: .sidebar) {
            ForEach(Array(ResultSection.sections(for: model.report?.type ?? .movies).enumerated()), id: \.element) { i, sec in
                Button(sec.title) { model.section = sec }
                    .keyboardShortcut(KeyEquivalent(Character("\(i + 1)")), modifiers: .command)
                    .disabled(model.report == nil || model.screen != .results)
            }
        }
    }
}
