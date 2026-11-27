import Foundation

// Swift mirrors of plexfixer/models.py as written into plan.json.
// Every field is tolerant: missing keys get a default, unknown keys are
// ignored, and a broken element of a big list is skipped (the engine is
// still growing, so new or changed fields must never stop the app).
// Paths are RELATIVE to the library root with "/" separators.

public struct FileEntry: Decodable, Hashable, Sendable {
    public var relpath: String
    public var name: String
    public var size: Int64
    public var mtime: Double
    public var kind: String
    public var artType: String?
    public var subLang: String?
    public var subFlags: [String]
    public var extraType: String?
    public var note: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        relpath = c.str("relpath") ?? ""
        name = c.str("name") ?? (relpath as NSString).lastPathComponent
        size = c.int64("size") ?? -1
        mtime = c.double("mtime") ?? 0
        kind = c.str("kind") ?? "other"
        artType = c.str("art_type")
        subLang = c.str("sub_lang")
        subFlags = c.strings("sub_flags")
        extraType = c.str("extra_type")
        note = c.str("note")
    }

    public init(relpath: String, size: Int64, kind: String) {
        self.relpath = relpath
        self.name = (relpath as NSString).lastPathComponent
        self.size = size
        self.mtime = 0
        self.kind = kind
        self.subFlags = []
    }
}

public struct ParsedName: Decodable, Hashable, Sendable {
    public var raw: String
    public var title: String
    public var normTitle: String
    public var year: Int?
    public var edition: String?
    public var quality: String?
    public var part: Int?
    public var releaseTags: [String]
    public var confidence: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        raw = c.str("raw") ?? ""
        title = c.str("title") ?? raw
        normTitle = c.str("norm_title") ?? title.lowercased()
        year = c.int("year")
        edition = c.str("edition")
        quality = c.str("quality")
        part = c.int("part")
        releaseTags = c.strings("release_tags")
        confidence = c.str("confidence") ?? "low"
    }
}

public struct NfoInfo: Decodable, Hashable, Sendable {
    public var relpath: String
    public var title: String?
    public var originalTitle: String?
    public var year: Int?
    public var imdbId: String?
    public var tmdbId: Int?
    public var runtimeMin: Int?
    public var setName: String?
    public var setTmdbId: Int?
    public var edition: String?
    public var error: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        relpath = c.str("relpath") ?? ""
        title = c.str("title")
        originalTitle = c.str("original_title")
        year = c.int("year")
        imdbId = c.str("imdb_id")
        tmdbId = c.int("tmdb_id")
        runtimeMin = c.int("runtime_min")
        setName = c.str("set_name")
        setTmdbId = c.int("set_tmdb_id")
        edition = c.str("edition")
        error = c.str("error")
    }
}

public struct ProbeInfo: Decodable, Hashable, Sendable {
    public var ok: Bool
    public var error: String?
    public var width: Int
    public var height: Int
    public var durationS: Double?
    public var videoCodec: String?
    public var bitRate: Int64?
    public var bitDepth: Int?
    public var hdr: String?
    public var audioCodec: String?
    public var audioChannels: Int?
    public var container: String?
    public var tier: Int
    public var tierLabel: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        ok = c.bool("ok") ?? false
        error = c.str("error")
        width = c.int("width") ?? 0
        height = c.int("height") ?? 0
        durationS = c.double("duration_s")
        videoCodec = c.str("video_codec")
        bitRate = c.int64("bit_rate")
        bitDepth = c.int("bit_depth")
        hdr = c.str("hdr")
        audioCodec = c.str("audio_codec")
        audioChannels = c.int("audio_channels")
        container = c.str("container")
        tier = c.int("tier") ?? 0
        tierLabel = c.str("tier_label") ?? "unknown"
    }
}

public struct MovieUnit: Decodable, Hashable, Sendable {
    public var id: String
    public var folderRelpath: String
    public var containerRelpath: String?
    public var videos: [FileEntry]
    public var samples: [FileEntry]
    public var extras: [FileEntry]
    public var subtitles: [FileEntry]
    public var artwork: [FileEntry]
    public var nfos: [FileEntry]
    public var junk: [FileEntry]
    public var system: [FileEntry]
    public var other: [FileEntry]
    public var sharedFolder: Bool
    public var discStructure: Bool
    public var parsedFolder: ParsedName?
    public var parsedFile: ParsedName?
    public var nfo: NfoInfo?
    public var probe: ProbeInfo?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        id = c.str("id") ?? ""
        folderRelpath = c.str("folder_relpath") ?? ""
        containerRelpath = c.str("container_relpath")
        videos = c.array("videos")
        samples = c.array("samples")
        extras = c.array("extras")
        subtitles = c.array("subtitles")
        artwork = c.array("artwork")
        nfos = c.array("nfos")
        junk = c.array("junk")
        system = c.array("system")
        other = c.array("other")
        sharedFolder = c.bool("shared_folder") ?? false
        discStructure = c.bool("disc_structure") ?? false
        parsedFolder = c.opt("parsed_folder")
        parsedFile = c.opt("parsed_file")
        nfo = c.opt("nfo")
        probe = c.opt("probe")
    }

    /// Bytes of the main video file(s).
    public var videoBytes: Int64 { videos.reduce(0) { $0 + max($1.size, 0) } }

    /// Bytes of everything in the movie (video, art, subtitles ...).
    public var allBytes: Int64 {
        [videos, samples, extras, subtitles, artwork, nfos, junk, system, other]
            .reduce(0) { total, group in total + group.reduce(0) { $0 + max($1.size, 0) } }
    }

    /// Best guess at the display title when there is no identity.
    public var fallbackTitle: String {
        nfo?.title ?? parsedFolder?.title ?? parsedFile?.title ?? (id as NSString).lastPathComponent
    }

    /// The poster image in the movie folder, if there is one.
    public var posterRelpath: String? {
        artwork.first(where: { $0.artType == "poster" })?.relpath
    }
}

public struct SkippedDir: Decodable, Hashable, Sendable {
    public var relpath: String
    public var reason: String
    public var sizeBytes: Int64
    public var fileCount: Int

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        relpath = c.str("relpath") ?? ""
        reason = c.str("reason") ?? ""
        sizeBytes = c.int64("size_bytes") ?? 0
        fileCount = c.int("file_count") ?? 0
    }
}

public struct ScanResult: Decodable, Sendable {
    public var root: String
    public var units: [MovieUnit]
    public var partialDownloads: [FileEntry]
    public var skippedDirs: [SkippedDir]
    public var emptyDirs: [String]
    public var looseFiles: [FileEntry]
    public var errors: [String]
    public var totalFiles: Int
    public var totalBytes: Int64

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        root = c.str("root") ?? ""
        units = c.array("units")
        partialDownloads = c.array("partial_downloads")
        skippedDirs = c.array("skipped_dirs")
        emptyDirs = c.strings("empty_dirs")
        looseFiles = c.array("loose_files")
        errors = c.strings("errors")
        totalFiles = c.int("total_files") ?? 0
        totalBytes = c.int64("total_bytes") ?? 0
    }

    public init() {
        root = ""; units = []; partialDownloads = []; skippedDirs = []; emptyDirs = []
        looseFiles = []; errors = []; totalFiles = 0; totalBytes = 0
    }
}

public struct Identity: Decodable, Hashable, Sendable {
    public var key: String
    public var title: String
    public var year: Int?
    public var edition: String?
    public var imdbId: String?
    public var tmdbId: Int?
    public var collection: String?
    public var collectionId: Int?
    public var source: String
    public var confidence: String
    public var notes: [String]

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        key = c.str("key") ?? ""
        title = c.str("title") ?? ""
        year = c.int("year")
        edition = c.str("edition")
        imdbId = c.str("imdb_id")
        tmdbId = c.int("tmdb_id")
        collection = c.str("collection")
        collectionId = c.int("collection_id")
        source = c.str("source") ?? "name-folder"
        confidence = c.str("confidence") ?? "low"
        notes = c.strings("notes")
    }
}

public struct Member: Decodable, Hashable, Sendable {
    public var unitId: String
    public var action: String
    public var reason: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        unitId = c.str("unit_id") ?? c.str("id") ?? ""
        action = c.str("action") ?? "review"
        reason = c.str("reason") ?? ""
    }
}

public struct DuplicateGroup: Decodable, Hashable, Sendable {
    public var groupId: String
    public var title: String
    public var year: Int?
    public var edition: String?
    public var identityKey: String
    public var members: [Member]
    public var keeperId: String?
    public var status: String
    public var kind: String
    public var flags: [String]
    public var reclaimBytes: Int64

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        groupId = c.str("group_id") ?? UUID().uuidString
        title = c.str("title") ?? ""
        year = c.int("year")
        edition = c.str("edition")
        identityKey = c.str("identity_key") ?? ""
        members = c.array("members")
        keeperId = c.str("keeper_id")
        status = c.str("status") ?? "review"
        kind = c.str("kind") ?? "duplicate"
        flags = c.strings("flags")
        reclaimBytes = c.int64("reclaim_bytes") ?? 0
    }
}

public struct QualityFlag: Decodable, Hashable, Sendable {
    public var unitId: String
    public var problem: String
    public var detail: String
    public var suggestedAction: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        unitId = c.str("unit_id") ?? ""
        problem = c.str("problem") ?? ""
        detail = c.str("detail") ?? ""
        suggestedAction = c.str("suggested_action") ?? "review"
    }
}

public struct Operation: Decodable, Hashable, Sendable {
    /// Position in plan.operations (operations have no id of their own).
    public var index: Int = 0
    public var op: String
    public var src: String?
    public var dst: String?
    public var reason: String
    public var unitId: String?
    public var sizeBytes: Int64
    public var status: String
    public var category: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        op = c.str("op") ?? ""
        src = c.str("src")
        dst = c.str("dst")
        reason = c.str("reason") ?? ""
        unitId = c.str("unit_id")
        sizeBytes = c.int64("size_bytes") ?? 0
        status = c.str("status") ?? "auto"
        category = c.str("category") ?? "organize"
    }
}

public struct LayoutItem: Decodable, Hashable, Sendable {
    public var unitId: String
    public var title: String
    public var year: Int?
    public var edition: String?
    public var collection: String?
    public var currentFolder: String
    public var targetFolder: String
    public var targetVideoNames: [String]
    public var changed: Bool
    public var missingArt: [String]
    public var notes: [String]

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        unitId = c.str("unit_id") ?? ""
        title = c.str("title") ?? ""
        year = c.int("year")
        edition = c.str("edition")
        collection = c.str("collection")
        currentFolder = c.str("current_folder") ?? ""
        targetFolder = c.str("target_folder") ?? currentFolder
        targetVideoNames = c.strings("target_video_names")
        changed = c.bool("changed") ?? (currentFolder != targetFolder)
        missingArt = c.strings("missing_art")
        notes = c.strings("notes")
    }
}

/// plan.json written by `python3 -m plexfixer scan`.
public struct Plan: Decodable, Sendable {
    public var root: String
    public var createdAt: String
    public var settings: [String: JSONValue]
    public var holdingDir: String
    public var scan: ScanResult
    public var identities: [String: Identity]
    public var groups: [DuplicateGroup]
    public var qualityFlags: [QualityFlag]
    public var layout: [LayoutItem]
    public var operations: [Operation]
    public var collections: [String: [String]]
    public var needsLookup: [String]
    public var summary: [String: JSONValue]
    public var version: Int

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        root = c.str("root") ?? ""
        createdAt = c.str("created_at") ?? ""
        settings = c.jsonObject("settings")
        holdingDir = c.str("holding_dir") ?? ""
        scan = c.opt("scan") ?? ScanResult()
        identities = c.dict("identities")
        groups = c.array("groups")
        qualityFlags = c.array("quality_flags")
        layout = c.array("layout")
        var ops: [Operation] = c.array("operations")
        for i in ops.indices { ops[i].index = i }
        operations = ops
        let rawCollections: [String: [LooseString]] = c.dict("collections")
        collections = rawCollections.mapValues { $0.compactMap { $0.value } }
        needsLookup = c.strings("needs_lookup")
        summary = c.jsonObject("summary")
        version = c.int("version") ?? 1
        if root.isEmpty { root = scan.root }
    }

    /// Reads and decodes a plan.json file. Call off the main thread: big plans are 10-20 MB.
    public static func load(from url: URL) throws -> Plan {
        let data = try Data(contentsOf: url, options: [.mappedIfSafe])
        return try JSONDecoder().decode(Plan.self, from: data)
    }

    public func summaryInt(_ key: String) -> Int? { summary[key]?.int }
    public func summaryInt64(_ key: String) -> Int64? { summary[key]?.int64 }
    public var probed: Bool { summary["probed"]?.bool ?? true }
    public var libraryType: String { settings["library_type"]?.string ?? "movies" }
}
