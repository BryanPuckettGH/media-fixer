import Foundation

// Swift mirror of intake-plan.json, written by
//   python3 -B -m plexfixer.intake scan <downloads> --library <movies> --out <dir>
// ("Add New Downloads"). Tolerant like PlanModels: missing keys get a default,
// unknown keys are ignored and a broken list element is skipped.
// Paths in items are RELATIVE: `src` to the downloads folder, `dst` to the library.

/// One file of a download and the name it gets in the library.
public struct IntakeFile: Decodable, Hashable, Sendable {
    public var src: String
    public var dst: String
    public var kind: String
    public var size: Int64
    public var mtime: Double

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        src = c.str("src") ?? ""
        dst = c.str("dst") ?? ""
        kind = c.str("kind") ?? "other"
        size = c.int64("size") ?? -1
        mtime = c.double("mtime") ?? 0
    }

    public init(src: String, dst: String, kind: String, size: Int64) {
        self.src = src; self.dst = dst; self.kind = kind; self.size = size; self.mtime = 0
    }
}

/// A file that stays in the downloads folder (sample, junk, packed copy...).
public struct IntakeLeftBehind: Decodable, Hashable, Sendable {
    public var src: String
    public var reason: String
    public var sizeBytes: Int64

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        src = c.str("src") ?? c.str("path") ?? ""
        reason = c.str("reason") ?? ""
        sizeBytes = c.int64("size_bytes") ?? 0
    }
}

/// The copy of the movie the library already has (shown next to the download).
public struct IntakeExisting: Decodable, Hashable, Sendable, Identifiable {
    public var folder: String
    public var unitId: String
    public var title: String?
    public var year: Int?
    public var edition: String?
    public var quality: String?
    public var sizeBytes: Int64
    public var id: String { unitId.isEmpty ? folder : unitId }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        folder = c.str("folder") ?? ""
        unitId = c.str("unit_id") ?? ""
        title = c.str("title")
        year = c.int("year")
        edition = c.str("edition")
        quality = c.str("quality")
        sizeBytes = c.int64("size_bytes") ?? 0
    }
}

/// Two or more downloads of one movie: the names they share when all are added.
public struct IntakeVersions: Decodable, Hashable, Sendable {
    public struct Copy: Decodable, Hashable, Sendable, Identifiable {
        public var id: String
        public var src: String
        public var quality: String?
        public var sizeBytes: Int64

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: AnyKey.self)
            id = c.str("id") ?? ""
            src = c.str("src") ?? id
            quality = c.str("quality")
            sizeBytes = c.int64("size_bytes") ?? 0
        }
    }

    public var dst: String
    public var files: [IntakeFile]
    /// Ids of the other downloads of this movie.
    public var with: [String]
    public var copies: [Copy]
    public var usable: Bool

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        dst = c.str("dst") ?? ""
        files = c.array("files")
        with = c.strings("with")
        copies = c.array("copies")
        usable = c.bool("usable") ?? false
    }
}

public struct IntakeIdentity: Decodable, Hashable, Sendable {
    public var key: String?
    public var source: String?
    public var confidence: String?
    public var imdbId: String?
    public var tmdbId: Int?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        key = c.str("key")
        source = c.str("source")
        confidence = c.str("confidence")
        imdbId = c.str("imdb_id")
        tmdbId = c.int("tmdb_id")
    }

    public init() {}
}

/// One movie found in the downloads folder.
public struct IntakeItem: Decodable, Hashable, Sendable, Identifiable {
    public enum Group: String, Sendable, CaseIterable {
        /// Added by Apply without asking.
        case auto
        /// Needs the user's tick (already in the library, two downloads, not sure...).
        case review
        /// Never added (still downloading, TV episode, folder name taken...).
        case blocked
    }

    public var id: String
    public var title: String
    public var year: Int?
    public var edition: String?
    public var quality: String?
    public var status: String
    public var canMove: Bool
    public var reason: String
    public var reasons: [String]
    public var notes: [String]
    public var src: String
    public var srcFolder: String
    public var srcAbs: String
    public var dst: String
    public var dstAbs: String
    public var collection: String?
    public var files: [IntakeFile]
    public var leftBehind: [IntakeLeftBehind]
    public var sizeBytes: Int64
    public var existing: [IntakeExisting]
    public var versions: IntakeVersions?
    public var identity: IntakeIdentity

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        id = c.str("id") ?? ""
        title = c.str("title") ?? id
        year = c.int("year")
        edition = c.str("edition")
        quality = c.str("quality")
        status = c.str("status") ?? "review"
        canMove = c.bool("can_move") ?? false
        reason = c.str("reason") ?? ""
        reasons = c.strings("reasons")
        notes = c.strings("notes")
        src = c.str("src") ?? id
        srcFolder = c.str("src_folder") ?? ""
        srcAbs = c.str("src_abs") ?? ""
        dst = c.str("dst") ?? ""
        dstAbs = c.str("dst_abs") ?? ""
        collection = c.str("collection")
        files = c.array("files")
        leftBehind = c.array("left_behind")
        sizeBytes = c.int64("size_bytes") ?? files.reduce(0) { $0 + max($1.size, 0) }
        existing = c.array("existing")
        versions = c.opt("versions", as: IntakeVersions.self)
        identity = c.opt("identity", as: IntakeIdentity.self) ?? IntakeIdentity()
    }

    public var group: Group {
        if !canMove { return .blocked }
        return status == "auto" ? .auto : .review
    }

    /// "The Matrix (1999)"
    public var displayTitle: String { Format.titleYear(title, year) }

    /// The movie file's new name ("The Matrix (1999) [1080p].mkv").
    public var newVideoName: String? {
        files.first(where: { $0.kind == "video" }).map { ($0.dst as NSString).lastPathComponent }
    }

    public var isAlreadyInLibrary: Bool { !existing.isEmpty }
    public var hasVersions: Bool { !(versions?.with.isEmpty ?? true) }
}

/// Something in the downloads folder that was not looked at (unfinished, skipped folder).
public struct IntakeLeftInInbox: Decodable, Hashable, Sendable {
    public var path: String
    public var reason: String
    public var sizeBytes: Int64

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        path = c.str("path") ?? ""
        reason = c.str("reason") ?? ""
        sizeBytes = c.int64("size_bytes") ?? 0
    }
}

public struct IntakeSummary: Decodable, Hashable, Sendable {
    public var downloads = 0
    public var auto = 0
    public var review = 0
    public var blocked = 0
    public var alreadyInLibrary = 0
    public var autoBytes: Int64 = 0
    public var leftInInbox = 0
    public var libraryMovies = 0
    public var probed = false
    public var differentDrives = false

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        downloads = c.int("downloads") ?? 0
        auto = c.int("auto") ?? 0
        review = c.int("review") ?? 0
        blocked = c.int("blocked") ?? 0
        alreadyInLibrary = c.int("already_in_library") ?? 0
        autoBytes = c.int64("auto_bytes") ?? 0
        leftInInbox = c.int("left_in_inbox") ?? 0
        libraryMovies = c.int("library_movies") ?? 0
        probed = c.bool("probed") ?? false
        differentDrives = c.bool("different_drives") ?? false
    }
}

/// intake-plan.json
public struct IntakePlan: Decodable, Sendable {
    public static let fileName = "intake-plan.json"

    public var kind: String
    public var version: Int
    public var createdAt: String
    public var inbox: String
    public var library: String
    public var holdingDir: String
    public var inboxHoldingDir: String?
    public var differentDrives: Bool
    public var probed: Bool
    public var target: MediaTarget
    public var items: [IntakeItem]
    public var leftInInbox: [IntakeLeftInInbox]
    public var summary: IntakeSummary

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        kind = c.str("kind") ?? ""
        version = c.int("version") ?? 1
        createdAt = c.str("created_at") ?? ""
        inbox = c.str("inbox") ?? ""
        library = c.str("library") ?? ""
        holdingDir = c.str("holding_dir") ?? ""
        inboxHoldingDir = c.str("inbox_holding_dir")
        differentDrives = c.bool("different_drives") ?? false
        probed = c.bool("probed") ?? false
        let settings = c.jsonObject("settings")
        target = settings["target"]?.string.flatMap(MediaTarget.init(rawValue:)) ?? .plex
        items = c.array("items")
        leftInInbox = c.array("left_in_inbox")
        summary = c.opt("summary", as: IntakeSummary.self) ?? IntakeSummary()
    }

    /// Reads intake-plan.json (a report folder or the file itself).
    public static func load(_ url: URL) throws -> IntakePlan {
        var isDir: ObjCBool = false
        var file = url
        if FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue {
            file = url.appendingPathComponent(fileName)
        }
        let plan = try JSONDecoder().decode(IntakePlan.self, from: Data(contentsOf: file))
        guard plan.kind == "intake-plan" else { throw IntakePlanError.notAnIntakePlan(file.path) }
        return plan
    }

    public func items(in group: IntakeItem.Group) -> [IntakeItem] { items.filter { $0.group == group } }

    /// The items Apply adds when the user leaves the ticks as they are.
    public var defaultChoice: Set<String> { Set(items.filter { $0.group == .auto }.map(\.id)) }

    /// The engine's `--include` / `--exclude` lists for a set of ticked item ids.
    public func lists(for chosen: Set<String>) -> (include: [String], exclude: [String]) {
        var include: [String] = [], exclude: [String] = []
        for item in items where item.canMove {
            let ticked = chosen.contains(item.id)
            if item.group == .auto && !ticked { exclude.append(item.id) }
            if item.group == .review && ticked { include.append(item.id) }
        }
        return (include.sorted(), exclude.sorted())
    }

    /// The size the chosen items add to the library.
    public func bytes(for chosen: Set<String>) -> Int64 {
        items.filter { $0.canMove && chosen.contains($0.id) }.reduce(0) { $0 + $1.sizeBytes }
    }
}

public enum IntakePlanError: Error, LocalizedError, Equatable {
    case notAnIntakePlan(String)
    public var errorDescription: String? {
        switch self {
        case .notAnIntakePlan(let p): return String(localized: "This is not an \"Add New Downloads\" plan: \(p)")
        }
    }
}

/// intake-result.json, written into the run folder by `intake apply --yes`.
public struct IntakeResult: Decodable, Sendable {
    public struct Entry: Decodable, Hashable, Sendable, Identifiable {
        public var id: String
        public var src: String
        public var dst: String?
        public var title: String?
        public var why: String?

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: AnyKey.self)
            id = c.str("id") ?? ""
            src = c.str("src") ?? id
            dst = c.str("dst")
            title = c.str("title")
            why = c.str("why")
        }
    }

    public var method: String
    public var added: [Entry]
    public var skipped: [Entry]
    public var failed: [Entry]
    public var runDir: String?
    public var interrupted: Bool
    public var stoppedEarly: Bool

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        method = c.str("method") ?? "move"
        added = c.array("added")
        skipped = c.array("skipped")
        failed = c.array("failed")
        runDir = c.str("run_dir")
        interrupted = c.bool("interrupted") ?? false
        stoppedEarly = c.bool("stopped_early") ?? false
    }

    public static func load(_ url: URL) throws -> IntakeResult {
        try JSONDecoder().decode(IntakeResult.self, from: Data(contentsOf: url))
    }
}

/// The optional "new downloads?" check on launch or when the app becomes active.
/// One quick, read-only look at the top of the downloads folder: no watcher,
/// no timer, no background agent.
public enum IntakeInbox {
    /// Extensions of downloads that are not finished yet (as the engine's PARTIAL_EXTS).
    public static let unfinishedExtensions: Set<String> = ["part", "!qb", "!ut", "crdownload", "partial", "download", "aria2", "tmp"]
    static let videoExtensions: Set<String> = ["mkv", "mp4", "m4v", "avi", "mov", "wmv", "mpg", "mpeg", "ts", "m2ts", "webm", "iso"]
    static let skippedFolders: Set<String> = ["incomplete", "downloading", "pending", "in progress", "_plex fixer holding"]

    /// How many things at the top of the folder look like finished movie downloads
    /// (a folder, or a video file). Hidden items, unfinished downloads and the
    /// download client's own "incomplete" folders are not counted. 0 when the
    /// folder cannot be read. Looks at no more than `limit` entries.
    public static func countNewItems(in folder: URL, limit: Int = 2000) -> Int {
        let fm = FileManager.default
        guard let names = try? fm.contentsOfDirectory(atPath: folder.path) else { return 0 }
        var count = 0
        for name in names.prefix(limit) {
            if name.hasPrefix(".") { continue }
            let ext = (name as NSString).pathExtension.lowercased()
            if unfinishedExtensions.contains(ext) { continue }
            if skippedFolders.contains(name.lowercased()) { continue }
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: folder.appendingPathComponent(name).path, isDirectory: &isDir) else { continue }
            if isDir.boolValue || videoExtensions.contains(ext) { count += 1 }
        }
        return count
    }
}
