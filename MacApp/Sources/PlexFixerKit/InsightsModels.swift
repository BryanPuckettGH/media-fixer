import Foundation

// insights.json, written by `python3 -B -m plexfixer.insights <report dir> --json-progress`
// next to plan.json (read-only, well under a second). Only the parts the app shows are
// decoded; every field is optional on the way in, so an older or newer engine never
// breaks the Library Stats page.

/// One bar of a chart: a quality, codec, HDR format, audio layout or decade.
public struct InsightBucket: Decodable, Hashable, Sendable, Identifiable {
    public var key: String
    public var label: String
    public var count: Int
    public var bytes: Int64
    public var percent: Double
    public var bytesPercent: Double
    /// Only for decades (1990 for "1990s").
    public var decade: Int?
    public var id: String { key }

    public init(key: String, label: String, count: Int, bytes: Int64 = 0, percent: Double = 0,
                bytesPercent: Double = 0, decade: Int? = nil) {
        self.key = key; self.label = label; self.count = count; self.bytes = bytes
        self.percent = percent; self.bytesPercent = bytesPercent; self.decade = decade
    }

    /// The engine writes chart labels in English; the words (not the format names) are translated here.
    static func localizedLabel(_ label: String) -> String {
        switch label {
        case "Unknown": return String(localized: "Unknown")
        case "Unknown year": return String(localized: "Unknown year")
        case "Other": return String(localized: "Other")
        case "Mono (1.0)": return String(localized: "Mono (1.0)")
        case "Stereo (2.0)": return String(localized: "Stereo (2.0)")
        case "5.1 surround": return String(localized: "5.1 surround")
        case "7.1 surround": return String(localized: "7.1 surround")
        case "Poster": return String(localized: "Poster")
        case "Background": return String(localized: "Background")
        case "Logo": return String(localized: "Logo")
        case "Clear art": return String(localized: "Clear art")
        case "Banner": return String(localized: "Banner")
        case "Disc": return String(localized: "Disc")
        case "Landscape": return String(localized: "Landscape")
        case "Can't be read": return String(localized: "Can't be read")
        case "No picture": return String(localized: "No picture")
        case "Very low quality": return String(localized: "Very low quality")
        case "Suspiciously small": return String(localized: "Suspiciously small")
        case "Looks like a sample clip": return String(localized: "Looks like a sample clip")
        default: return label
        }
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        key = c.str("key") ?? ""
        label = Self.localizedLabel(c.str("label") ?? key)
        count = c.int("count") ?? 0
        bytes = c.int64("bytes") ?? 0
        percent = c.double("percent") ?? 0
        bytesPercent = c.double("bytes_percent") ?? 0
        decade = c.int("decade")
    }
}

/// One copy of a movie (the biggest files, and the base of a space hog).
public struct InsightCopy: Decodable, Hashable, Sendable, Identifiable {
    /// The unit id: the video's path relative to the library folder.
    public var unitId: String
    public var title: String
    public var year: Int?
    public var quality: String
    public var sizeBytes: Int64
    public var runtimeMin: Int?
    public var bitrateMbps: Double?
    /// Folder relative to the library ("" for a loose file in the root).
    public var folder: String
    public var id: String { unitId }
    public var displayTitle: String { Format.titleYear(title, year) }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        unitId = c.str("unit_id") ?? ""
        title = c.str("title") ?? (unitId as NSString).lastPathComponent
        year = c.int("year")
        quality = c.str("quality") ?? String(localized: "Unknown")
        sizeBytes = c.int64("size_bytes") ?? 0
        runtimeMin = c.int("runtime_min")
        bitrateMbps = c.double("bitrate_mbps")
        folder = c.str("folder") ?? ""
    }
}

/// A copy whose bit rate is far above what is typical for its quality in this library.
public struct SpaceHog: Decodable, Hashable, Sendable, Identifiable {
    public var copy: InsightCopy
    public var typicalMbps: Double?
    /// bit rate / typical bit rate (2.0 or more).
    public var ratio: Double?
    /// About how much smaller a typical copy of the same length would be.
    public var extraBytes: Int64
    public var id: String { copy.unitId }

    public init(from decoder: Decoder) throws {
        copy = try InsightCopy(from: decoder)
        let c = try decoder.container(keyedBy: AnyKey.self)
        typicalMbps = c.double("typical_mbps")
        ratio = c.double("ratio")
        extraBytes = c.int64("extra_bytes") ?? 0
    }
}

/// A movie whose best copy is below 1080p.
public struct UpgradeCandidate: Decodable, Hashable, Sendable, Identifiable {
    public var unitId: String
    public var title: String
    public var year: Int?
    public var quality: String
    public var width: Int?
    public var height: Int?
    public var sizeBytes: Int64
    public var copies: Int
    public var reason: String
    public var id: String { unitId }
    public var displayTitle: String { Format.titleYear(title, year) }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        unitId = c.str("unit_id") ?? ""
        title = c.str("title") ?? (unitId as NSString).lastPathComponent
        year = c.int("year")
        quality = c.str("quality") ?? String(localized: "Unknown")
        width = c.int("width")
        height = c.int("height")
        sizeBytes = c.int64("size_bytes") ?? 0
        copies = c.int("copies") ?? 1
        reason = c.str("reason") ?? ""
    }
}

/// The typical bit rate of one quality, and from what it was worked out.
public struct BitrateByQuality: Decodable, Hashable, Sendable, Identifiable {
    public var key: String
    public var label: String
    public var samples: Int
    /// "library" (the median of this library's checked copies) or "reference" (a fixed value).
    public var source: String
    public var typicalMbps: Double?
    public var thresholdMbps: Double?
    public var id: String { key }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        key = c.str("key") ?? ""
        label = c.str("label") ?? key
        samples = c.int("samples") ?? 0
        source = c.str("source") ?? ""
        typicalMbps = c.double("typical_mbps")
        thresholdMbps = c.double("threshold_mbps")
    }
}

public struct InsightTotals: Decodable, Hashable, Sendable {
    public var movies = 0
    public var copies = 0
    public var videoFiles = 0
    public var videoBytes: Int64 = 0
    public var files = 0
    public var bytes: Int64 = 0
    public var runtimeHours: Double = 0
    public var hdrCopies = 0
    public var collections = 0
    public var upgradeCandidates = 0
    public var spaceHogs = 0
    public var spaceHogsExtraBytes: Int64 = 0
    public var duplicateBytes: Int64 = 0

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        movies = c.int("movies") ?? 0
        copies = c.int("copies") ?? 0
        videoFiles = c.int("video_files") ?? 0
        videoBytes = c.int64("video_bytes") ?? 0
        files = c.int("files") ?? 0
        bytes = c.int64("bytes") ?? 0
        runtimeHours = c.double("runtime_hours") ?? 0
        hdrCopies = c.int("hdr_copies") ?? 0
        collections = c.int("collections") ?? 0
        upgradeCandidates = c.int("upgrade_candidates") ?? 0
        spaceHogs = c.int("space_hogs") ?? 0
        spaceHogsExtraBytes = c.int64("space_hogs_extra_bytes") ?? 0
        duplicateBytes = c.int64("duplicate_bytes") ?? 0
    }
}

/// The whole insights.json.
public struct LibraryInsights: Decodable, Hashable, Sendable {
    public static let fileName = "insights.json"

    public var kind: String
    public var version: Int
    public var root: String
    public var probed: Bool
    public var totals: InsightTotals
    /// Plain-English sentences, most interesting first.
    public var highlights: [String]
    public var quality: [InsightBucket]
    public var codecs: [InsightBucket]
    public var hdr: [InsightBucket]
    public var audio: [InsightBucket]
    public var decades: [InsightBucket]
    public var biggest: [InsightCopy]
    public var upgradeCandidates: [UpgradeCandidate]
    public var spaceHogs: [SpaceHog]
    public var bitrateByQuality: [BitrateByQuality]

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        kind = c.str("kind") ?? ""
        version = c.int("version") ?? 0
        root = c.str("root") ?? ""
        probed = c.bool("probed") ?? false
        totals = c.opt("totals", as: InsightTotals.self) ?? InsightTotals()
        highlights = c.strings("highlights")
        quality = c.array("quality")
        codecs = c.array("codecs")
        hdr = c.array("hdr")
        audio = c.array("audio")
        decades = c.array("decades")
        biggest = c.array("biggest")
        upgradeCandidates = c.array("upgrade_candidates")
        spaceHogs = c.array("space_hogs")
        bitrateByQuality = c.array("bitrate_by_quality")
    }

    /// Fails for a file that is not an insights.json at all.
    public static func decode(_ data: Data) throws -> LibraryInsights {
        let v = try JSONDecoder().decode(LibraryInsights.self, from: data)
        guard v.kind == "insights" || (v.kind.isEmpty && !v.highlights.isEmpty) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        return v
    }

    public static func load(from url: URL) throws -> LibraryInsights {
        try decode(Data(contentsOf: url))
    }

    /// Buckets worth drawing (the engine always lists every bucket, zeros included).
    public static func nonEmpty(_ buckets: [InsightBucket]) -> [InsightBucket] {
        buckets.filter { $0.count > 0 }
    }
}
