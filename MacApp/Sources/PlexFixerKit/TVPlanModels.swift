import Foundation

// tv-plan.json written by `python3 -m plexfixer.tv scan`.
// Same tolerance rules as PlanModels.swift.

public struct TVEpisode: Decodable, Hashable, Sendable, Identifiable {
    public var id: String
    public var season: Int
    public var episodes: [Int]
    public var title: String?
    public var current: String
    public var target: String
    public var tierLabel: String?
    public var width: Int
    public var height: Int
    public var sizeBytes: Int64
    public var action: String
    public var reason: String
    public var status: String
    public var airDate: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        current = c.str("current") ?? c.str("relpath") ?? ""
        id = c.str("id") ?? current
        season = c.int("season") ?? 0
        let eps = c.array("episodes", of: Int.self)
        episodes = eps.isEmpty ? (c.int("episode").map { [$0] } ?? []) : eps
        title = c.str("title")
        target = c.str("target") ?? current
        tierLabel = c.str("tier_label")
        width = c.int("width") ?? 0
        height = c.int("height") ?? 0
        sizeBytes = c.int64("size_bytes") ?? 0
        action = c.str("action") ?? "keep"
        reason = c.str("reason") ?? ""
        status = c.str("status") ?? "auto"
        airDate = c.str("date") ?? c.str("air_date") ?? c.str("airdate")
    }

    public var changed: Bool { current != target }
    /// The TV apply renames or moves it without asking (it can still be unticked).
    public var automatic: Bool { status == "auto" && action != "review" }

    /// "S01E02" or "S01E01-E02".
    public var code: String {
        let s = String(format: "S%02d", season)
        guard let first = episodes.first else { return s }
        var text = s + String(format: "E%02d", first)
        if episodes.count > 1, let last = episodes.last { text += String(format: "-E%02d", last) }
        return text
    }
}

public struct TVSeason: Decodable, Hashable, Sendable, Identifiable {
    public var season: Int
    public var episodes: [TVEpisode]
    public var id: Int { season }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        season = c.int("season") ?? 0
        episodes = c.array("episodes")
    }

    public var label: String { season == 0 ? String(localized: "Specials") : String(localized: "Season \(String(season))") }
}

public struct TVShow: Decodable, Hashable, Sendable, Identifiable {
    public var id: String
    public var title: String
    public var year: Int?
    public var tvmazeId: Int?
    public var tvdbId: Int?
    public var currentFolders: [String]
    public var targetFolder: String
    public var seasons: [TVSeason]

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        title = c.str("title") ?? String(localized: "Unknown show")
        id = c.str("id") ?? title
        year = c.int("year")
        tvmazeId = c.int("tvmaze_id")
        tvdbId = c.int("tvdb_id")
        currentFolders = c.strings("current_folders")
        targetFolder = c.str("target_folder") ?? (currentFolders.first ?? title)
        seasons = c.array("seasons")
    }

    public var episodeCount: Int { seasons.reduce(0) { $0 + $1.episodes.count } }
    public var changedCount: Int { seasons.reduce(0) { $0 + $1.episodes.filter(\.changed).count } }
    public var displayTitle: String { year.map { "\(title) (\($0))" } ?? title }
    /// Where the show is now, in words ("" = files loose in the TV folder itself).
    public var currentPlaces: String {
        let folders = currentFolders.filter { !$0.isEmpty }
        var names = folders
        if folders.count < currentFolders.count { names.append(Self.looseInTVFolder) }
        return names.isEmpty ? targetFolder : names.joined(separator: " · ")
    }

    /// How episodes sitting at the top of the TV folder (no show folder) are described.
    public static let looseInTVFolder = String(localized: "loose in the TV folder")
}

public struct TVDuplicateMember: Decodable, Hashable, Sendable {
    public var id: String
    public var action: String
    public var reason: String
    public var tierLabel: String?
    public var sizeBytes: Int64

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        id = c.str("id") ?? c.str("unit_id") ?? ""
        action = c.str("action") ?? "review"
        reason = c.str("reason") ?? ""
        tierLabel = c.str("tier_label")
        sizeBytes = c.int64("size_bytes") ?? 0
    }
}

public struct TVDuplicate: Decodable, Hashable, Sendable, Identifiable {
    public var key: String
    public var title: String
    public var keeperId: String?
    public var members: [TVDuplicateMember]
    public var status: String
    public var id: String { key }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        key = c.str("key") ?? UUID().uuidString
        title = c.str("title") ?? key
        keeperId = c.str("keeper_id")
        members = c.array("members")
        status = c.str("status") ?? "review"
    }
}

public struct TVLooseItem: Decodable, Hashable, Sendable, Identifiable {
    public var relpath: String
    public var reason: String
    public var sizeBytes: Int64
    public var id: String { relpath }

    public init(from decoder: Decoder) throws {
        // Accept {"relpath","reason"} objects or bare strings.
        if let c = try? decoder.container(keyedBy: AnyKey.self) {
            relpath = c.str("relpath") ?? c.str("src") ?? c.str("path") ?? ""
            reason = c.str("reason") ?? ""
            sizeBytes = c.int64("size_bytes") ?? c.int64("size") ?? 0
        } else {
            let s = try decoder.singleValueContainer()
            relpath = (try? s.decode(String.self)) ?? ""
            reason = ""
            sizeBytes = 0
        }
    }
}

public struct TVPlan: Decodable, Sendable {
    public var kind: String
    public var version: Int
    public var root: String
    public var createdAt: String
    public var holdingDir: String
    public var settings: [String: JSONValue]
    public var shows: [TVShow]
    public var duplicates: [TVDuplicate]
    public var operations: [Operation]
    public var notEpisodes: [TVLooseItem]
    public var junk: [TVLooseItem]
    public var summary: [String: JSONValue]

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        kind = c.str("kind") ?? "tv-plan"
        version = c.int("version") ?? 1
        root = c.str("root") ?? ""
        createdAt = c.str("created_at") ?? ""
        holdingDir = c.str("holding_dir") ?? ""
        settings = c.jsonObject("settings")
        shows = c.array("shows")
        duplicates = c.array("duplicates")
        var ops: [Operation] = c.array("operations")
        for i in ops.indices { ops[i].index = i }
        operations = ops
        notEpisodes = c.array("not_episodes")
        junk = c.array("junk")
        summary = c.jsonObject("summary")
    }

    public static func load(from url: URL) throws -> TVPlan {
        let data = try Data(contentsOf: url, options: [.mappedIfSafe])
        return try JSONDecoder().decode(TVPlan.self, from: data)
    }

    public var episodeCount: Int { shows.reduce(0) { $0 + $1.episodeCount } }
    public var changedCount: Int { shows.reduce(0) { $0 + $1.changedCount } }
}

// MARK: - "Need a look" items (operations with status "review")

/// Why the engine would not do an operation without asking.
public enum TVReviewKind: String, CaseIterable, Sendable, Identifiable {
    case unsureName, duplicate, notEpisode, other
    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .unsureName: return String(localized: "Not sure about the episode")
        case .duplicate: return String(localized: "Duplicate copies to check")
        case .notEpisode: return String(localized: "May not be an episode")
        case .other: return String(localized: "Other items")
        }
    }

    public var detail: String {
        switch self {
        case .unsureName: return String(localized: "The file name could be read more than one way. Approve a rename only when the new name is right.")
        case .duplicate: return String(localized: "These copies were not compared fully (for example not checked with ffprobe, or their lengths differ). Approve to move the extra copy to the holding folder.")
        case .notEpisode: return String(localized: "These files may not be episodes. Approve only if the plan is right.")
        case .other: return String(localized: "Approve to let Media Fixer do these too.")
        }
    }

    public var symbol: String {
        switch self {
        case .unsureName: return "questionmark.circle"
        case .duplicate: return "square.on.square"
        case .notEpisode: return "film"
        case .other: return "ellipsis.circle"
        }
    }

    static func of(_ op: Operation) -> TVReviewKind {
        switch op.category {
        case "duplicate": return .duplicate
        case "not_episode", "not_episodes", "not-episode": return .notEpisode
        case "organize": return .unsureName
        default: return op.op == "move" ? .unsureName : .other
        }
    }
}

/// One thing the user can approve: an episode (with the files that follow it) or a
/// single file. `approvalKey` is what goes into `tv apply --approve FILE`: the
/// engine matches it against each operation's `unit_id` and `src`.
public struct TVReviewItem: Identifiable, Hashable, Sendable {
    public var approvalKey: String
    public var kind: TVReviewKind
    public var operations: [Operation]
    public var id: String { approvalKey }

    /// The operation on the item itself (the episode file), else the first one.
    public var main: Operation {
        operations.first { $0.src == approvalKey } ?? operations[0]
    }

    /// The engine's own reason, without the generic "rename/move to Plex's layout" wrapper.
    public var reason: String { TVReviewItem.plainReason(main.reason) }

    public var sizeBytes: Int64 { operations.reduce(0) { $0 + $1.sizeBytes } }

    static func plainReason(_ r: String) -> String {
        let prefix = "rename/move to Plex's layout ("
        if r.hasPrefix(prefix), r.hasSuffix(")") {
            return String(r.dropFirst(prefix.count).dropLast())
        }
        return r
    }
}

public struct TVReviewGroup: Identifiable, Sendable {
    public var kind: TVReviewKind
    public var items: [TVReviewItem]
    public var id: String { kind.rawValue }
}

extension TVPlan {
    /// Every operation with status "review", as approvable items grouped by reason
    /// (in TVReviewKind order; plan order inside a group).
    public var reviewGroups: [TVReviewGroup] {
        var order: [String] = []
        var byKey: [String: TVReviewItem] = [:]
        for op in operations where op.status == "review" && op.op != "mkdir" {
            guard let key = [op.unitId, op.src].compactMap({ $0 }).first(where: { !$0.isEmpty }) else { continue }
            if byKey[key] == nil {
                order.append(key)
                byKey[key] = TVReviewItem(approvalKey: key, kind: TVReviewKind.of(op), operations: [op])
            } else {
                byKey[key]?.operations.append(op)
                // the item's own file decides its kind (sidecars follow it)
                if op.src == key { byKey[key]?.kind = TVReviewKind.of(op) }
            }
        }
        let items = order.compactMap { byKey[$0] }
        return TVReviewKind.allCases.compactMap { kind in
            let rows = items.filter { $0.kind == kind }
            return rows.isEmpty ? nil : TVReviewGroup(kind: kind, items: rows)
        }
    }
}
