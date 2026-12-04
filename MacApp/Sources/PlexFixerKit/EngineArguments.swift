import Foundation

/// Movies or TV shows. TV libraries use the `plexfixer.tv` module.
public enum LibraryType: String, Codable, CaseIterable, Sendable, Identifiable {
    case movies
    case tv
    public var id: String { rawValue }
    public var title: String { self == .movies ? String(localized: "Movies") : String(localized: "TV Shows") }
    public var module: String { self == .movies ? "plexfixer" : "plexfixer.tv" }
    public var symbol: String { self == .movies ? "film" : "tv" }
}

/// UserDefaults keys shared by the Settings window (@AppStorage) and the
/// argument builder, so both always agree.
public enum SettingsKey {
    public static let keepPolicy = "dup.keepPolicy"            // highest | lowest | smallest
    public static let fourK = "dup.fourK"                      // ask | fourKOnly | keepBoth
    public static let minQuality = "dup.minQuality"            // 360 | 480 | 576 | 720
    public static let qualityTags = "naming.qualityTags"       // Bool
    public static let idTag = "naming.idTag"                   // none | imdb | tmdb
    public static let useCollections = "naming.collections"    // Bool
    public static let collectionMin = "naming.collectionMin"   // Int >= 2
    public static let episodeTitles = "naming.episodeTitles"   // Bool
    public static let tvIdTag = "naming.tvIdTag"               // none | tvdb
    public static let online = "online.enabled"                // Bool
    public static let onlineSource = "online.source"           // auto | free | tmdb
    public static let useProbe = "probe.enabled"               // Bool
    public static let ffprobePath = "probe.ffprobePath"        // String ("" = find it)
    public static let workers = "probe.workers"                // 1...16
    public static let pythonPath = "engine.pythonPath"         // String ("" = find it)
    public static let showPreviewFirst = "fix.showPreviewFirst" // Bool
    public static let target = "target"                        // plex | jellyfin | emby | kodi | infuse | generic
}

/// Which media player the library is tidied for. Plex is the engine's default.
public enum MediaTarget: String, CaseIterable, Codable, Sendable, Identifiable {
    case plex, jellyfin, emby, kodi, infuse, generic
    public var id: String { rawValue }
    public static let `default` = MediaTarget.plex

    public var title: String {
        switch self {
        case .plex: return "Plex"
        case .jellyfin: return "Jellyfin"
        case .emby: return "Emby"
        case .kodi: return "Kodi"
        case .infuse: return "Infuse"
        case .generic: return String(localized: "Just tidy my files")
        }
    }
    public var detail: String {
        switch self {
        case .plex: return String(localized: "Plex-style names and collection folders. The default.")
        case .jellyfin: return String(localized: "Names and folders Jellyfin matches reliably.")
        case .emby: return String(localized: "Names and folders Emby matches reliably.")
        case .kodi: return String(localized: "Names and folders Kodi's scrapers understand.")
        case .infuse: return String(localized: "Tidy names for Infuse on Apple TV, iPhone and iPad.")
        case .generic: return String(localized: "Clean, readable names that work anywhere.")
        }
    }
    public var symbol: String {
        switch self {
        case .plex: return "play.rectangle.fill"
        case .jellyfin: return "externaldrive.connected.to.line.below"
        case .emby: return "server.rack"
        case .kodi: return "tv.and.mediabox"
        case .infuse: return "appletv.fill"
        case .generic: return "sparkles"
        }
    }
    /// How the app talks about the program that reads the library.
    public var serverName: String { self == .generic ? String(localized: "your media server") : title }
    /// "Optimized for Jellyfin" / "Tidied for any media player".
    public var headline: String { self == .generic ? String(localized: "Just tidying files") : String(localized: "Optimized for \(title)") }

    /// The saved choice (Plex when nothing valid is saved).
    public static func current(_ d: UserDefaults = .standard) -> MediaTarget {
        d.string(forKey: SettingsKey.target).flatMap(MediaTarget.init(rawValue:)) ?? .plex
    }
}

public enum KeepPolicy: String, CaseIterable, Codable, Sendable, Identifiable {
    case highest, lowest, smallest
    public var id: String { rawValue }
    public var title: String {
        switch self {
        case .highest: return String(localized: "Highest quality")
        case .lowest: return String(localized: "Lowest quality that is still OK")
        case .smallest: return String(localized: "Smallest file")
        }
    }
    public var explanation: String {
        switch self {
        case .highest: return String(localized: "Keep the copy with the best real picture. Recommended.")
        case .lowest: return String(localized: "Keep the lowest resolution that is still above your minimum quality. Saves space.")
        case .smallest: return String(localized: "Keep the smallest readable file that is still above your minimum quality.")
        }
    }
}

public enum FourKChoice: String, CaseIterable, Codable, Sendable, Identifiable {
    case ask, fourKOnly, keepBoth
    public var id: String { rawValue }
    public var title: String {
        switch self {
        case .ask: return String(localized: "Ask me")
        case .fourKOnly: return String(localized: "Keep only the 4K copy")
        case .keepBoth: return String(localized: "Keep both")
        }
    }
}

public enum IdTag: String, CaseIterable, Codable, Sendable, Identifiable {
    case none, imdb, tmdb
    public var id: String { rawValue }
    public var title: String {
        switch self {
        case .none: return String(localized: "None")
        case .imdb: return "IMDb  {imdb-tt0123456}"
        case .tmdb: return "TMDB  {tmdb-123}"
        }
    }
}

public enum OnlineSource: String, CaseIterable, Codable, Sendable, Identifiable {
    case auto, free, tmdb
    public var id: String { rawValue }
    public var title: String {
        switch self {
        case .auto: return String(localized: "Automatic")
        case .free: return String(localized: "Free (no account needed)")
        case .tmdb: return String(localized: "TMDB (needs your API key)")
        }
    }
}

/// Every choice from the Settings window that changes how a scan plans things.
public struct ScanOptions: Equatable, Codable, Sendable {
    public var keepPolicy: KeepPolicy = .highest
    public var fourK: FourKChoice = .ask
    public var minQuality: Int = 720
    public var qualityTags: Bool = true
    public var idTag: IdTag = .none
    public var useCollections: Bool = true
    public var collectionMin: Int = 2
    public var episodeTitles: Bool = true
    public var tvIdTag: String = "none"
    public var online: Bool = false
    public var onlineSource: OnlineSource = .auto
    public var useProbe: Bool = true
    public var workers: Int = 8
    public var target: MediaTarget = .plex

    public init() {}

    public static let minQualityChoices = [360, 480, 576, 720]
    /// The app's default minimum quality (the engine's own default is 480).
    public static let defaultMinQuality = 720
    static let engineMinQuality = 480

    /// Reads the saved choices (missing keys = defaults = the engine's own defaults).
    public init(defaults d: UserDefaults) {
        if let s = d.string(forKey: SettingsKey.keepPolicy), let v = KeepPolicy(rawValue: s) { keepPolicy = v }
        if let s = d.string(forKey: SettingsKey.fourK), let v = FourKChoice(rawValue: s) { fourK = v }
        if d.object(forKey: SettingsKey.minQuality) != nil {
            let q = d.integer(forKey: SettingsKey.minQuality)
            if Self.minQualityChoices.contains(q) { minQuality = q }
        }
        if d.object(forKey: SettingsKey.qualityTags) != nil { qualityTags = d.bool(forKey: SettingsKey.qualityTags) }
        if let s = d.string(forKey: SettingsKey.idTag), let v = IdTag(rawValue: s) { idTag = v }
        if d.object(forKey: SettingsKey.useCollections) != nil { useCollections = d.bool(forKey: SettingsKey.useCollections) }
        if d.object(forKey: SettingsKey.collectionMin) != nil { collectionMin = max(2, d.integer(forKey: SettingsKey.collectionMin)) }
        if d.object(forKey: SettingsKey.episodeTitles) != nil { episodeTitles = d.bool(forKey: SettingsKey.episodeTitles) }
        if let s = d.string(forKey: SettingsKey.tvIdTag), ["none", "tvdb"].contains(s) { tvIdTag = s }
        if d.object(forKey: SettingsKey.online) != nil { online = d.bool(forKey: SettingsKey.online) }
        if let s = d.string(forKey: SettingsKey.onlineSource), let v = OnlineSource(rawValue: s) { onlineSource = v }
        if d.object(forKey: SettingsKey.useProbe) != nil { useProbe = d.bool(forKey: SettingsKey.useProbe) }
        target = MediaTarget.current(d)
        if d.object(forKey: SettingsKey.workers) != nil { workers = min(16, max(1, d.integer(forKey: SettingsKey.workers))) }
    }
}

/// Builds the exact engine command lines (everything after the python path).
/// Flags are only added when a choice differs from the engine's default, so
/// a default scan plans exactly what the command line always did.
public enum EngineArgs {
    /// `-B -m plexfixer scan <library> --json-progress --no-open (--ffprobe P | --no-probe) ...`
    public static func movieScan(library: String, out: String?, options o: ScanOptions,
                                 ffprobe: String?, noProbe: Bool = false) -> [String] {
        var a = ["-B", "-m", LibraryType.movies.module, "scan", library, "--json-progress", "--no-open"]
        if let out { a += ["--out", out] }
        if noProbe || !o.useProbe || ffprobe == nil {
            a.append("--no-probe")
        } else if let ffprobe {
            a += ["--ffprobe", ffprobe]
        }
        if o.workers != 8 { a += ["--workers", String(o.workers)] }
        if o.keepPolicy != .highest { a += ["--keep", o.keepPolicy.rawValue] }
        switch o.fourK {
        case .ask: break
        case .fourKOnly: a.append("--4k-only")
        case .keepBoth: a.append("--keep-1080p-with-4k")
        }
        if o.minQuality != ScanOptions.engineMinQuality { a += ["--min-quality", String(o.minQuality)] }
        if !o.qualityTags { a.append("--no-quality-tags") }
        if o.idTag != .none { a += ["--id-tag", o.idTag.rawValue] }
        if !o.useCollections {
            a.append("--no-collections")
        } else if o.collectionMin != 2 {
            a += ["--collection-min", String(max(2, o.collectionMin))]
        }
        if o.online {
            a.append("--online")
            if o.onlineSource != .auto { a += ["--online-source", o.onlineSource.rawValue] }
        }
        if o.target != .plex { a += ["--target", o.target.rawValue] }
        return a
    }

    /// `-B -m plexfixer.tv scan <folder> --json-progress (--ffprobe P | --no-probe) ...`
    /// Only the flags the TV scan understands (no --4k-only, collections or movie id tags).
    public static func tvScan(library: String, out: String?, options o: ScanOptions,
                              ffprobe: String?, noProbe: Bool = false) -> [String] {
        var a = ["-B", "-m", LibraryType.tv.module, "scan", library, "--json-progress"]
        if let out { a += ["--out", out] }
        if noProbe || !o.useProbe || ffprobe == nil {
            a.append("--no-probe")
        } else if let ffprobe {
            a += ["--ffprobe", ffprobe]
        }
        if o.workers != 8 { a += ["--workers", String(o.workers)] }
        if o.keepPolicy != .highest { a += ["--keep", o.keepPolicy.rawValue] }
        if o.minQuality != ScanOptions.engineMinQuality { a += ["--min-quality", String(o.minQuality)] }
        if o.online { a.append("--online") }
        if !o.episodeTitles { a.append("--no-episode-titles") }
        if !o.qualityTags { a.append("--no-quality-tags") }
        if o.tvIdTag == "tvdb" { a += ["--id-tag", "tvdb"] }
        if o.target != .plex { a += ["--target", o.target.rawValue] }
        return a
    }

    public static func scan(type: LibraryType, library: String, out: String?, options: ScanOptions,
                            ffprobe: String?, noProbe: Bool = false) -> [String] {
        type == .movies
            ? movieScan(library: library, out: out, options: options, ffprobe: ffprobe, noProbe: noProbe)
            : tvScan(library: library, out: out, options: options, ffprobe: ffprobe, noProbe: noProbe)
    }

    /// Clean-up (stage 1). Without `yes` the engine only previews.
    public static func apply(type: LibraryType = .movies, report: String, yes: Bool, excludeFile: String?,
                             only: [String] = []) -> [String] {
        var a = ["-B", "-m", type.module, "apply", report]
        if yes { a.append("--yes") }
        for o in only { a += ["--only", o] }
        if let excludeFile { a += ["--exclude", excludeFile] }
        a.append("--json-progress")
        return a
    }

    /// Rename & organize (stage 2, movies only).
    public static func tidy(report: String, yes: Bool, leaveAloneFile: String?) -> [String] {
        var a = ["-B", "-m", LibraryType.movies.module, "tidy", report]
        if yes { a.append("--yes") }
        if let leaveAloneFile { a += ["--leave-alone", leaveAloneFile] }
        a.append("--json-progress")
        return a
    }

    /// `-m plexfixer.artwork fetch <report dir> --yes --json-progress`
    public static func artworkFetch(report: String, yes: Bool = true) -> [String] {
        var a = ["-B", "-m", "plexfixer.artwork", "fetch", report]
        if yes { a.append("--yes") }
        a.append("--json-progress")
        return a
    }

    public static func artworkUndo(runDir: String, yes: Bool = true) -> [String] {
        var a = ["-B", "-m", "plexfixer.artwork", "undo", runDir]
        if yes { a.append("--yes") }
        a.append("--json-progress")
        return a
    }

    /// Kept for older callers: a movie (clean-up / tidy-up) or TV run.
    public static func undo(runDir: String, tv: Bool, yes: Bool = true) -> [String] {
        undo(runDir: runDir, kind: tv ? "tv" : "cleanup", yes: yes)
    }

    /// The engine module that undoes a run of this kind (the `kind` of a history entry).
    /// Unknown kinds fall back to the main engine; a run folder named "... tv" is a TV run.
    public static func undoModule(kind: String, runDir: String = "") -> String {
        switch kind.lowercased() {
        case "cleanup", "tidy": return LibraryType.movies.module
        case "tv": return LibraryType.tv.module
        case "split": return "plexfixer.split"
        case "intake": return "plexfixer.intake"
        case "artwork": return "plexfixer.artwork"
        case "nfo": return "plexfixer.nfo_write"
        default: return runDir.hasSuffix(" tv") ? LibraryType.tv.module : LibraryType.movies.module
        }
    }

    /// `-m <module for kind> undo <run dir> --yes --json-progress`
    public static func undo(runDir: String, kind: String, yes: Bool = true) -> [String] {
        var a = ["-B", "-m", undoModule(kind: kind, runDir: runDir), "undo", runDir]
        if yes { a.append("--yes") }
        a.append("--json-progress")
        return a
    }

    public static func history(library: String) -> [String] {
        ["-B", "-m", LibraryType.movies.module, "history", library, "--json"]
    }

    /// The command as a person would type it in Terminal (for the log and "copy command").
    public static func shellLine(executable: String, arguments: [String]) -> String {
        ([executable] + arguments).map(quote).joined(separator: " ")
    }

    static func quote(_ s: String) -> String {
        let safe = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_./=:,+@%")
        if !s.isEmpty, s.unicodeScalars.allSatisfy({ safe.contains($0) }) { return s }
        return "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}

/// The user's ticks in the results views, turned into the engine's
/// `--exclude FILE` / `--leave-alone FILE` lists.
public struct Selections: Equatable, Sendable {
    /// Duplicate copies the user does NOT want removed (unit ids).
    public var keptCopies: Set<String> = []
    /// Clean-up operations the user unticked (their `src`).
    public var skippedCleanup: Set<String> = []
    /// Movies whose names must stay as they are (unit ids).
    public var leaveAlone: Set<String> = []

    public init() {}

    public var isEmpty: Bool { keptCopies.isEmpty && skippedCleanup.isEmpty && leaveAlone.isEmpty }

    /// The strings for `apply --exclude FILE`: unit ids of kept copies, and
    /// the src of each unticked clean-up item (never a unit id, which would
    /// skip everything tagged with that movie).
    public var excludeList: [String] { keptCopies.sorted() + skippedCleanup.sorted() }

    public var leaveAloneList: [String] { leaveAlone.sorted() }

    /// Writes a JSON list of strings to a new file in `folder`. nil when the list is empty.
    public static func writeList(_ list: [String], named name: String, in folder: URL) throws -> URL? {
        guard !list.isEmpty else { return nil }
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let url = folder.appendingPathComponent("\(DateParsing.folderStamp()) \(name).json")
        let data = try JSONSerialization.data(withJSONObject: list, options: [.prettyPrinted])
        try data.write(to: url, options: .atomic)
        return url
    }
}
