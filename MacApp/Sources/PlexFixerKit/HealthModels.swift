import Foundation

// health.json, written by `python3 -B -m plexfixer.health check <report dir> --json-progress`
// into the report folder. The check only READS the videos (ffmpeg decodes three short
// pieces of each into its null output). Exit 3 = ffmpeg is missing (the app bundles
// only ffprobe), 130 = stopped; a stopped check still saves what it found so far.

public enum HealthStatus: String, Sendable, Hashable, CaseIterable {
    case damaged, ok, unchecked

    public var title: String {
        switch self {
        case .damaged: return String(localized: "Damaged")
        case .ok: return String(localized: "Plays OK")
        case .unchecked: return String(localized: "Not checked")
        }
    }
}

/// One video's result.
public struct VideoHealth: Decodable, Hashable, Sendable, Identifiable {
    /// Path relative to the library folder.
    public var relpath: String
    public var ok: Bool
    public var status: HealthStatus
    /// Plain-English sentences ("Ends early: ... (probably an incomplete download).").
    public var problems: [String]
    public var notes: [String]
    public var checkedWindows: Int
    public var seconds: Double
    public var sizeBytes: Int64?
    public var durationS: Double?
    public var playedToS: Double?
    public var decodeErrors: Int
    public var id: String { relpath }
    public var name: String { (relpath as NSString).lastPathComponent }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        relpath = c.str("relpath") ?? ""
        ok = c.bool("ok") ?? false
        status = c.str("status").flatMap(HealthStatus.init(rawValue:)) ?? (ok ? .ok : .unchecked)
        problems = c.strings("problems")
        notes = c.strings("notes")
        checkedWindows = c.int("checked_windows") ?? 0
        seconds = c.double("seconds") ?? 0
        sizeBytes = c.int64("size_bytes")
        durationS = c.double("duration_s")
        playedToS = c.double("played_to_s")
        decodeErrors = c.int("decode_errors") ?? 0
    }

    /// What to tell a person, in one line.
    public var plainProblem: String {
        if let first = problems.first { return problems.count > 1 ? String(localized: "\(first) (and \(String(problems.count - 1)) more)") : first }
        switch status {
        case .ok: return String(localized: "Plays from start to end.")
        case .damaged: return String(localized: "Something is wrong with this file.")
        case .unchecked: return String(localized: "Could not be checked.")
        }
    }
}

public struct HealthSkip: Decodable, Hashable, Sendable, Identifiable {
    public var relpath: String
    public var reason: String
    public var id: String { relpath }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        relpath = c.str("relpath") ?? ""
        reason = c.str("reason") ?? ""
    }
}

public struct HealthSummary: Decodable, Hashable, Sendable {
    public var total = 0
    public var checked = 0
    public var ok = 0
    public var damaged = 0
    public var unchecked = 0
    public var skipped = 0
    public var decodeErrors = 0
    public var seconds: Double = 0

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        total = c.int("total") ?? 0
        checked = c.int("checked") ?? 0
        ok = c.int("ok") ?? 0
        damaged = c.int("damaged") ?? 0
        unchecked = c.int("unchecked") ?? 0
        skipped = c.int("skipped") ?? 0
        decodeErrors = c.int("decode_errors") ?? 0
        seconds = c.double("seconds") ?? 0
    }
}

/// The whole health.json.
public struct HealthReport: Decodable, Hashable, Sendable {
    public static let fileName = "health.json"

    public var kind: String
    public var version: Int
    public var createdAt: String?
    public var root: String
    public var ffmpeg: String?
    /// false when the check was stopped part way.
    public var complete: Bool
    public var cancelled: Bool
    public var videos: [VideoHealth]
    public var skipped: [HealthSkip]
    public var summary: HealthSummary

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        kind = c.str("kind") ?? ""
        version = c.int("version") ?? 0
        createdAt = c.str("created_at")
        root = c.str("root") ?? ""
        ffmpeg = c.str("ffmpeg")
        complete = c.bool("complete") ?? false
        cancelled = c.bool("cancelled") ?? false
        videos = c.array("videos")
        skipped = c.array("skipped")
        summary = c.opt("summary", as: HealthSummary.self) ?? HealthSummary()
    }

    public static func decode(_ data: Data) throws -> HealthReport {
        let v = try JSONDecoder().decode(HealthReport.self, from: data)
        guard v.kind == "health" else { throw CocoaError(.fileReadCorruptFile) }
        return v
    }

    public static func load(from url: URL) throws -> HealthReport {
        try decode(Data(contentsOf: url))
    }

    /// Damaged first, then not checked, then the ones that play; by name inside each.
    public func videos(_ status: HealthStatus) -> [VideoHealth] {
        videos.filter { $0.status == status }
            .sorted { $0.relpath.localizedStandardCompare($1.relpath) == .orderedAscending }
    }
}

/// The deep check needs ffmpeg, which the app does not bundle (only ffprobe).
public enum FFmpegLocator {
    /// Homebrew's places (Apple silicon, Intel).
    public static let homebrewCandidates = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"]
    public static let installCommand = "brew install ffmpeg"

    /// ffmpeg next to the ffprobe in use (when that is not the bundled one), else Homebrew's.
    public static func find(nearFFprobe ffprobe: String? = nil,
                            candidates: [String] = homebrewCandidates,
                            isExecutable: (String) -> Bool = { FileManager.default.isExecutableFile(atPath: $0) }) -> String? {
        var list: [String] = []
        if let ffprobe, !ffprobe.isEmpty {
            list.append(((ffprobe as NSString).deletingLastPathComponent as NSString).appendingPathComponent("ffmpeg"))
        }
        list += candidates
        return list.first(where: isExecutable)
    }

    /// Is Homebrew itself installed (so the explanation can show the one-line install)?
    public static func homebrewInstalled(isExecutable: (String) -> Bool = { FileManager.default.isExecutableFile(atPath: $0) }) -> Bool {
        isExecutable("/opt/homebrew/bin/brew") || isExecutable("/usr/local/bin/brew")
    }
}
