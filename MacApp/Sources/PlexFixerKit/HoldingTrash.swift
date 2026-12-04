import Foundation

/// Moving one finished run folder out of the holding folder into the Finder Trash.
///
/// The engine never deletes anything; this is the user's own choice, made in the
/// History screen, and it only ever sends a whole run folder to the Trash (from
/// where it can still be put back with Finder). Only a folder that sits directly
/// inside a holding folder is accepted.
public enum HoldingTrash {
    /// The default name of the holding folder (the engine's `holding_dirname`).
    public static let holdingName = "_Plex Fixer Holding"

    public enum Failure: Error, LocalizedError, Equatable {
        case notARunFolder(String)
        case missing(String)
        case couldNotTrash(String)

        public var errorDescription: String? {
            switch self {
            case .notARunFolder(let p): return String(localized: "Only a run folder inside the holding folder can be moved to the Trash (\(p)).")
            case .missing(let p): return String(localized: "That run folder is not there any more (\(p)).")
            case .couldNotTrash(let why): return String(localized: "The folder could not be moved to the Trash: \(why)")
            }
        }
    }

    /// True when `runDir` is a folder directly inside the holding folder.
    /// `holdingDir` is the holding folder the app knows from the scan report; when it
    /// is empty, the run folder's parent must be named like the holding folder.
    public static func isRunFolder(_ runDir: String, holdingDir: String = "") -> Bool {
        let run = standardized(runDir)
        guard run.hasPrefix("/"), !run.contains("/../"), !run.hasSuffix("/..") else { return false }
        let parent = (run as NSString).deletingLastPathComponent
        let name = (run as NSString).lastPathComponent
        guard !name.isEmpty, name != ".", name != "..", parent != "/", parent != run else { return false }
        let holding = standardized(holdingDir)
        if !holding.isEmpty && holding != "/" {
            // The prefix check: the run folder must be holding + "/" + one name.
            guard run.hasPrefix(holding + "/"), parent == holding else { return false }
        }
        let parentName = (parent as NSString).lastPathComponent
        return parentName == holdingName || (!holding.isEmpty && parent == holding)
    }

    /// Moves the whole run folder to the Trash. Returns where it went (if known).
    @discardableResult
    public static func trash(runDir: String, holdingDir: String = "", fileManager: FileManager = .default) throws -> URL? {
        guard isRunFolder(runDir, holdingDir: holdingDir) else { throw Failure.notARunFolder(runDir) }
        let url = URL(fileURLWithPath: standardized(runDir), isDirectory: true)
        var isDir: ObjCBool = false
        // A symbolic link is never followed: only a real folder goes.
        let values = try? url.resourceValues(forKeys: [.isSymbolicLinkKey])
        guard fileManager.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue,
              values?.isSymbolicLink != true else { throw Failure.missing(runDir) }
        var result: NSURL?
        do {
            try fileManager.trashItem(at: url, resultingItemURL: &result)
        } catch {
            throw Failure.couldNotTrash(error.localizedDescription)
        }
        return result as URL?
    }

    /// Runs older than `days` (by their date) that still hold something in the
    /// holding folder (not undone), and their total size.
    public static func oldRuns(_ runs: [HistoryRun], olderThanDays days: Int = 30, now: Date = Date()) -> (count: Int, bytes: Int64) {
        let cutoff = now.addingTimeInterval(-Double(days) * 86_400)
        let old = runs.filter { run in
            guard let d = run.date, d < cutoff else { return false }
            return !run.undone && run.bytes > 0
        }
        return (old.count, old.reduce(0) { $0 + $1.bytes })
    }

    static func standardized(_ path: String) -> String {
        guard !path.isEmpty else { return "" }
        var p = (path as NSString).standardizingPath
        while p.count > 1 && p.hasSuffix("/") { p.removeLast() }
        return p
    }
}

extension HistoryRun {
    /// "3 days ago", "2 months ago" for the run's date ("" when it has none).
    public func ageText(now: Date = Date()) -> String {
        guard let d = date else { return "" }
        if now.timeIntervalSince(d) < 60 { return String(localized: "just now") }
        let f = RelativeDateTimeFormatter()
        f.unitsStyle = .full
        f.dateTimeStyle = .named
        return f.localizedString(for: d, relativeTo: now)
    }
}
