import Foundation

// split-plan.json, written by
//   python3 -B -m plexfixer.split scan <movies> --tv-dest <tv> --out <dir> --json-progress
// Items are whole show folders, season folders or loose episode files (with their side
// files) that sit in the movie folder. "auto" items move unless excluded; "review" items
// stay put unless the person includes them explicitly. Moves are renames on one drive.

public struct SplitItem: Decodable, Hashable, Sendable, Identifiable {
    /// The item id: its name in the movie folder (what --exclude / --include take).
    public var id: String
    public var src: String
    public var dst: String
    public var srcRel: String
    /// Where it goes, relative to the TV folder.
    public var dstRel: String
    /// show-folder | season-folder | episode
    public var kind: String
    /// The show folder it goes into ("Fargo (2014)").
    public var show: String
    public var seasons: [Int]
    public var episodes: Int
    public var reason: String
    public var sizeBytes: Int64
    /// auto | review
    public var status: String
    public var isDir: Bool
    /// Files moved with it (1 for a folder, the episode plus side files for a loose file).
    public var moveCount: Int

    public var needsReview: Bool { status != "auto" }

    public var kindTitle: String {
        switch kind {
        case "show-folder": return String(localized: "Show folder")
        case "season-folder": return String(localized: "Season folder")
        case "episode": return String(localized: "Episode")
        default: return kind.capitalized
        }
    }

    public var seasonText: String? {
        guard !seasons.isEmpty else { return nil }
        if seasons.count == 1 { return String(localized: "Season \(String(seasons[0]))") }
        return String(localized: "Seasons \(seasons.map(String.init).joined(separator: ", "))")
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        id = c.str("id") ?? c.str("src_rel") ?? ""
        src = c.str("src") ?? ""
        dst = c.str("dst") ?? ""
        srcRel = c.str("src_rel") ?? id
        dstRel = c.str("dst_rel") ?? ""
        kind = c.str("kind") ?? ""
        show = c.str("show") ?? ""
        seasons = c.array("seasons", of: Int.self)
        episodes = c.int("episodes") ?? 0
        reason = c.str("reason") ?? ""
        sizeBytes = c.int64("size_bytes") ?? 0
        status = c.str("status") ?? "review"
        isDir = c.bool("is_dir") ?? false
        moveCount = max(1, c.array("moves", of: SkipValue.self).count)
    }
}

public struct SplitLeftAlone: Decodable, Hashable, Sendable, Identifiable {
    public var relpath: String
    public var reason: String
    public var id: String { relpath }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        relpath = c.str("relpath") ?? ""
        reason = c.str("reason") ?? ""
    }
}

public struct SplitSummary: Decodable, Hashable, Sendable {
    public var items = 0
    public var auto = 0
    public var review = 0
    public var shows = 0
    public var episodes = 0
    public var bytes: Int64 = 0
    public var autoBytes: Int64 = 0
    public var moviesLeftAlone = 0

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        items = c.int("items") ?? 0
        auto = c.int("auto") ?? 0
        review = c.int("review") ?? 0
        shows = c.int("shows") ?? 0
        episodes = c.int("episodes") ?? 0
        bytes = c.int64("bytes") ?? 0
        autoBytes = c.int64("auto_bytes") ?? 0
        moviesLeftAlone = c.int("movies_left_alone") ?? 0
    }
}

/// The whole split-plan.json.
public struct SplitPlan: Decodable, Hashable, Sendable {
    public static let fileName = "split-plan.json"

    public var kind: String
    public var version: Int
    public var root: String
    public var tvDest: String
    public var tvDestExists: Bool
    public var createdAt: String?
    public var holdingDir: String
    public var sameVolume: Bool
    public var items: [SplitItem]
    public var leftAlone: [SplitLeftAlone]
    public var summary: SplitSummary

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        kind = c.str("kind") ?? ""
        version = c.int("version") ?? 0
        root = c.str("root") ?? ""
        tvDest = c.str("tv_dest") ?? ""
        tvDestExists = c.bool("tv_dest_exists") ?? false
        createdAt = c.str("created_at")
        holdingDir = c.str("holding_dir") ?? ""
        sameVolume = c.bool("same_volume") ?? true
        items = c.array("items")
        leftAlone = c.array("left_alone")
        summary = c.opt("summary", as: SplitSummary.self) ?? SplitSummary()
    }

    public static func decode(_ data: Data) throws -> SplitPlan {
        let v = try JSONDecoder().decode(SplitPlan.self, from: data)
        guard v.kind == "split-plan" else { throw CocoaError(.fileReadCorruptFile) }
        return v
    }

    public static func load(from url: URL) throws -> SplitPlan {
        try decode(Data(contentsOf: url))
    }
}

/// The person's ticks in the split preview. "auto" items move unless excluded;
/// "review" items move only when included explicitly (the engine's own rule).
public struct SplitSelection: Equatable, Sendable {
    public var excluded: Set<String> = []
    public var included: Set<String> = []

    public init() {}

    public func willMove(_ item: SplitItem) -> Bool {
        item.needsReview ? included.contains(item.id) : !excluded.contains(item.id)
    }

    public mutating func set(_ item: SplitItem, move: Bool) {
        if item.needsReview {
            if move { included.insert(item.id) } else { included.remove(item.id) }
        } else {
            if move { excluded.remove(item.id) } else { excluded.insert(item.id) }
        }
    }

    public func moving(_ plan: SplitPlan) -> [SplitItem] { plan.items.filter(willMove) }

    /// For `split apply --exclude FILE` (only ids that are in the plan).
    public func excludeList(_ plan: SplitPlan) -> [String] {
        plan.items.filter { !$0.needsReview && excluded.contains($0.id) }.map(\.id).sorted()
    }

    /// For `split apply --include FILE`.
    public func includeList(_ plan: SplitPlan) -> [String] {
        plan.items.filter { $0.needsReview && included.contains($0.id) }.map(\.id).sorted()
    }
}
