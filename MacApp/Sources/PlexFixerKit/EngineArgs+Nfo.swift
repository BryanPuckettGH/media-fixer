import Foundation

/// Info files (.nfo) for Kodi, Jellyfin and Emby: `python3 -m plexfixer.nfo_write`.
/// The engine only adds files, never replaces one, and refuses to run for Plex.
extension EngineArgs {
    /// The media players that read .nfo files. Plex ignores them, so a Plex library stays untouched.
    public static let nfoTargets: Set<MediaTarget> = [.kodi, .jellyfin, .emby]

    /// The target a report was scanned for, when that target reads .nfo files (else nil).
    /// The menu and the engine both go by the report's own target, so they always agree.
    public static func nfoTarget(planSettings settings: [String: JSONValue]) -> MediaTarget? {
        guard let raw = settings["target"]?.string?.lowercased(),
              let target = MediaTarget(rawValue: raw), nfoTargets.contains(target) else { return nil }
        return target
    }

    /// `-B -m plexfixer.nfo_write fetch <report dir> [--target T] [--yes] --json-progress`
    public static func nfoWrite(report: String, target: MediaTarget?, yes: Bool = true) -> [String] {
        var a = ["-B", "-m", "plexfixer.nfo_write", "fetch", report]
        if let target { a += ["--target", target.rawValue] }
        if yes { a.append("--yes") }
        a.append("--json-progress")
        return a
    }

    /// `-B -m plexfixer.nfo_write undo <run dir> [--yes] --json-progress`
    public static func nfoUndo(runDir: String, yes: Bool = true) -> [String] {
        var a = ["-B", "-m", "plexfixer.nfo_write", "undo", runDir]
        if yes { a.append("--yes") }
        a.append("--json-progress")
        return a
    }
}

/// The lines the app shows after an info-file run (from the engine's `done` summary).
public struct NfoRunSummary: Equatable, Sendable {
    public var created: Int
    public var alreadyThere: Int
    public var leftAlone: Int
    public var failed: Int
    public var skippedFiles: Int
    public var interrupted: Bool

    public init(created: Int = 0, alreadyThere: Int = 0, leftAlone: Int = 0, failed: Int = 0,
                skippedFiles: Int = 0, interrupted: Bool = false) {
        self.created = created; self.alreadyThere = alreadyThere; self.leftAlone = leftAlone
        self.failed = failed; self.skippedFiles = skippedFiles; self.interrupted = interrupted
    }

    public init(summary s: [String: JSONValue], interrupted: Bool = false) {
        created = s["created"]?.int ?? 0
        alreadyThere = s["already_there"]?.int ?? 0
        leftAlone = s["skipped_items"]?.int ?? 0
        failed = s["failed"]?.int ?? 0
        skippedFiles = s["skipped_files"]?.int ?? 0
        self.interrupted = interrupted || (s["interrupted"]?.bool ?? false)
    }

    public var headline: String {
        created == 1 ? String(localized: "Added 1 info file (.nfo).")
            : String(localized: "Added \(created.formatted()) info files (.nfo).")
    }

    /// Headline first, then what was left alone, then the safety promise.
    public var lines: [String] {
        var out = [headline]
        if alreadyThere > 0 {
            out.append(alreadyThere == 1
                ? String(localized: "1 already had one. That file was not touched.")
                : String(localized: "\(alreadyThere.formatted()) already had one. Those files were not touched."))
        }
        let alone = leftAlone + skippedFiles
        if alone > 0 {
            out.append(alone == 1
                ? String(localized: "1 was left alone (no IMDb or TMDB id, not renamed yet, or not sure which movie it is).")
                : String(localized: "\(alone.formatted()) were left alone (no IMDb or TMDB id, not renamed yet, or not sure which movie it is)."))
        }
        if failed > 0 { out.append(String(localized: "\(failed.formatted()) could not be written.")) }
        if interrupted { out.append(String(localized: "It was stopped early. Everything added so far is on the undo list.")) }
        out.append(String(localized: "Only new files were added. Nothing was renamed, moved or deleted. You can undo this from History & Undo."))
        return out
    }
}
