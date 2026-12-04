import Foundation
import PlexFixerKit

/// The parts of the results window.
enum ResultSection: String, CaseIterable, Identifiable, Hashable {
    case overview, duplicates, rename, collections, cleanup, quality, attention, stats, tvShows, missingEpisodes, history
    var id: String { rawValue }

    var title: String {
        switch self {
        case .overview: return String(localized: "Overview")
        case .duplicates: return String(localized: "Duplicates")
        case .rename: return String(localized: "Rename & Organize")
        case .collections: return String(localized: "Collections")
        case .cleanup: return String(localized: "Clean-up")
        case .quality: return String(localized: "Quality")
        case .attention: return String(localized: "Needs Attention")
        case .stats: return String(localized: "Library Stats")
        case .missingEpisodes: return String(localized: "Missing Episodes")
        case .tvShows: return String(localized: "TV Shows")
        case .history: return String(localized: "History & Undo")
        }
    }

    var symbol: String {
        switch self {
        case .overview: return "square.grid.2x2"
        case .duplicates: return "square.on.square"
        case .rename: return "character.cursor.ibeam"
        case .collections: return "rectangle.stack"
        case .cleanup: return "sparkles"
        case .quality: return "exclamationmark.triangle"
        case .attention: return "exclamationmark.bubble"
        case .stats: return "chart.bar"
        case .missingEpisodes: return "list.bullet.rectangle"
        case .tvShows: return "tv"
        case .history: return "clock.arrow.circlepath"
        }
    }

    static func sections(for type: LibraryType) -> [ResultSection] {
        type == .movies
            ? [.overview, .duplicates, .rename, .collections, .cleanup, .quality, .attention, .stats, .history]
            : [.overview, .tvShows, .duplicates, .cleanup, .attention, .missingEpisodes, .history]
    }
}

/// A plan that is loaded in the window.
@Observable
final class LoadedReport: Identifiable {
    @ObservationIgnored let id = UUID()
    let reportDir: URL
    let planURL: URL
    let type: LibraryType
    let movies: LibraryIndex?
    let tv: TVIndex?
    let loadedAt = Date()

    init(reportDir: URL, planURL: URL, movies: LibraryIndex) {
        self.reportDir = reportDir; self.planURL = planURL; self.type = .movies; self.movies = movies; self.tv = nil
        refreshReachability()
    }

    init(reportDir: URL, planURL: URL, tv: TVIndex) {
        self.reportDir = reportDir; self.planURL = planURL; self.type = .tv; self.movies = nil; self.tv = tv
        refreshReachability()
    }

    var root: String { movies?.plan.root ?? tv?.plan.root ?? "" }
    var holdingDir: String { movies?.plan.holdingDir ?? tv?.plan.holdingDir ?? "" }
    var createdAt: Date? { DateParsing.parse(movies?.plan.createdAt ?? tv?.plan.createdAt ?? "") }
    var libraryName: String { (root as NSString).lastPathComponent }

    var reportHTML: URL? {
        for name in ["report.html", "tv-report.html"] {
            let u = reportDir.appendingPathComponent(name)
            if FileManager.default.fileExists(atPath: u.path) { return u }
        }
        return nil
    }

    /// Checked once when the report loads (and on refreshReachability), never on every view refresh:
    /// a stat on a sleeping network drive can block the main thread.
    private(set) var libraryReachable: Bool = false

    func refreshReachability() {
        libraryReachable = Self.isReachable(root)
    }

    /// Does the stat off the main thread (a sleeping network drive can take
    /// seconds to answer) and sets the result on the main thread.
    @MainActor
    func refreshReachabilityInBackground() async {
        let path = root
        let ok = await Task.detached(priority: .utility) { LoadedReport.isReachable(path) }.value
        libraryReachable = ok
    }

    nonisolated static func isReachable(_ root: String) -> Bool {
        var isDir: ObjCBool = false
        return !root.isEmpty && FileManager.default.fileExists(atPath: root, isDirectory: &isDir) && isDir.boolValue
    }
}

/// What the engine is doing right now (scan, clean-up, ...).
@Observable
final class Job {
    enum Kind: String { case scan, cleanup, tidy, fixAll, undo, preview, artwork }

    struct Step: Identifiable, Equatable {
        let id: Int
        let title: String
        var state: State = .waiting
        enum State: Equatable { case waiting, running, done, failed }
    }

    let kind: Kind
    var title: String
    var steps: [Step]
    var phase: String = ""
    var phaseMessage: String?
    var done: Int = 0
    var total: Int = 0
    var startedAt = Date()
    var stepStartedAt = Date()
    var messages: [String] = []
    var warnings: [String] = []
    var cancelRequested = false
    /// When Stop was pressed (for offering "Stop Now" if the engine does not answer).
    var cancelRequestedAt: Date?
    var process: EngineProcess?
    var logURL: URL?

    init(kind: Kind, title: String, steps: [String]) {
        self.kind = kind
        self.title = title
        self.steps = steps.enumerated().map { Step(id: $0.offset, title: $0.element) }
    }

    /// Only a scan may be stopped hard; fixes stop between two moves.
    var changesFiles: Bool { kind == .cleanup || kind == .tidy || kind == .fixAll || kind == .undo || kind == .artwork }

    var currentStepIndex: Int? { steps.firstIndex { $0.state == .running } }

    func begin(step: Int) {
        for i in steps.indices where i < step && steps[i].state == .running { steps[i].state = .done }
        if steps.indices.contains(step) { steps[step].state = .running }
        phase = ""; phaseMessage = nil; done = 0; total = 0
        stepStartedAt = Date()
    }

    func finish(step: Int, ok: Bool) {
        if steps.indices.contains(step) { steps[step].state = ok ? .done : .failed }
    }

    func handle(_ event: EngineEvent) {
        switch event {
        case .phase(let p, let m):
            phase = p; phaseMessage = m; done = 0; total = 0
        case .progress(let p, let d, let t, let m):
            if let p, !p.isEmpty { phase = p }
            done = d; total = t
            if let m, !m.isEmpty { phaseMessage = m }
        case .log(let level, let m):
            guard !m.isEmpty else { return }
            if level == "warning" || level == "error" { warnings.append(m); if warnings.count > 50 { warnings.removeFirst() } }
            messages.append(m)
            if messages.count > 200 { messages.removeFirst(messages.count - 200) }
        case .text(let s):
            messages.append(s)
            if messages.count > 200 { messages.removeFirst(messages.count - 200) }
        default:
            break
        }
    }
}

/// A recently scanned library on the Welcome screen.
struct RecentLibrary: Codable, Identifiable, Hashable {
    var path: String
    var type: LibraryType
    var lastScan: Date?
    var lastReport: String?
    var id: String { path }
    var name: String { (path as NSString).lastPathComponent }
}

/// The confirmation sheets for fixes.
enum FixKind: String, Identifiable {
    case duplicates, cleanup, tidy, fixAll, artwork
    var id: String { rawValue }
}

enum ActiveSheet: Identifiable {
    case confirm(FixKind)
    case ffprobeMissing(library: String, type: LibraryType)
    case outcome(OutcomeSummary)
    case preview(PreviewSummary)
    case confirmUndo(HistoryRun)
    case setup
    case targetPicker

    var id: String {
        switch self {
        case .confirm(let k): return "confirm-\(k.rawValue)"
        case .ffprobeMissing: return "ffprobe"
        case .outcome(let o): return "outcome-\(o.id)"
        case .preview(let p): return "preview-\(p.id)"
        case .confirmUndo(let r): return "undo-\(r.runDir)"
        case .setup: return "setup"
        case .targetPicker: return "target"
        }
    }
}

struct OutcomeSummary: Identifiable {
    let id = UUID()
    var title: String
    var symbol: String
    var ok: Bool
    var lines: [String]
    var details: [String] = []
    var runDir: String?
    var logURL: URL?
    var offerRescan: Bool
}

struct PreviewSummary: Identifiable {
    let id = UUID()
    var kind: FixKind
    var items: [PreviewItem]
    var textLines: [String]
}

/// The user's choices (kept copies, skipped items, names to leave alone) could not be saved.
struct SelectionSaveError: Error {
    var message: String
}

struct AlertInfo: Identifiable {
    let id = UUID()
    var title: String
    var message: String
    var logURL: URL?
}

/// Files the user asked to move to the Trash (waiting for the confirmation alert).
/// The absolute URLs are worked out (and checked to be inside the library)
/// when the request is made, so a later report change cannot redirect them.
struct TrashRequest: Identifiable {
    let id = UUID()
    var root: String
    var items: [(rel: String, url: URL)]
    var relpaths: [String] { items.map(\.rel) }
    var names: [String] { items.map { $0.url.lastPathComponent } }
}
