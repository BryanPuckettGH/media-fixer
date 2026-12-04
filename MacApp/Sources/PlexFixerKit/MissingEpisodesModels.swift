import Foundation

// missing-episodes.json written by `python3 -m plexfixer.episodes_missing <tv report dir>`.
// Same tolerance rules as PlanModels.swift: unknown keys are ignored, missing or
// wrongly typed values fall back to defaults, a broken array element is skipped.

/// One aired episode that is not in the library.
public struct MissingEpisode: Decodable, Hashable, Sendable, Identifiable {
    public var season: Int
    public var episode: Int?
    public var title: String?
    public var airdate: String?
    public var id: String { "\(season)|\(episode.map(String.init) ?? "-")|\(title ?? "")|\(airdate ?? "")" }

    public init(season: Int, episode: Int?, title: String?, airdate: String?) {
        self.season = season
        self.episode = episode
        self.title = title
        self.airdate = airdate
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        season = c.int("season") ?? 0
        episode = c.int("episode")
        title = c.str("title")
        airdate = c.str("airdate")
    }

    /// "S02E11", "S00" for a special without a number.
    public var code: String {
        let s = String(format: "S%02d", season)
        guard let episode else { return s }
        return s + String(format: "E%02d", episode)
    }

    /// One line for "Copy List": "S02E11  Booze Cruise  (2006-01-05)".
    public var listLine: String {
        var line = code
        if let title, !title.isEmpty { line += "  " + title }
        if let airdate, !airdate.isEmpty { line += "  (\(airdate))" }
        return line
    }
}

public struct MissingSeason: Decodable, Hashable, Sendable, Identifiable {
    public var season: Int
    public var have: Int
    public var totalAired: Int
    public var total: Int
    public var status: String
    public var complete: Bool
    public var missing: [MissingEpisode]
    public var id: Int { season }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        season = c.int("season") ?? 0
        have = c.int("have") ?? 0
        totalAired = c.int("total_aired") ?? 0
        total = c.int("total") ?? totalAired
        status = c.str("status") ?? "complete"
        var rows: [MissingEpisode] = c.array("missing")
        // the rows carry no season of their own (specials keep their TVmaze season apart)
        for i in rows.indices where rows[i].season == 0 { rows[i].season = season }
        missing = rows
        complete = c.bool("complete") ?? missing.isEmpty
    }

    public var label: String { season == 0 ? String(localized: "Specials") : String(localized: "Season \(String(season))") }
    /// Not one aired episode of this season is in the library.
    public var notInLibrary: Bool { status == "not_in_library" }
}

/// A file whose season/episode number TVmaze does not know (possible misnumbering).
public struct UnknownPresentEpisode: Decodable, Hashable, Sendable, Identifiable {
    public var season: Int
    public var episode: Int?
    public var airdate: String?
    public var files: [String]
    public var id: String { "\(season)|\(episode.map(String.init) ?? "-")|\(airdate ?? "")|\(files.first ?? "")" }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        season = c.int("season") ?? 0
        episode = c.int("episode")
        airdate = c.str("airdate")
        files = c.strings("files")
    }

    public var code: String {
        if let episode { return String(format: "S%02dE%02d", season, episode) }
        return airdate ?? String(format: "S%02d", season)
    }
}

public struct MissingSpecial: Decodable, Hashable, Sendable {
    public var season: Int?
    public var title: String?
    public var airdate: String?
    public var type: String
    public var aired: Bool
    public var found: Bool

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        season = c.int("season")
        title = c.str("title")
        airdate = c.str("airdate")
        type = c.str("type") ?? "special"
        aired = c.bool("aired") ?? false
        found = c.bool("found") ?? false
    }
}

public struct PossibleShowMatch: Decodable, Hashable, Sendable {
    public var tvmazeId: Int?
    public var name: String?
    public var year: Int?
    public var country: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        tvmazeId = c.int("tvmaze_id")
        name = c.str("name")
        year = c.int("year")
        country = c.str("country")
    }
}

public struct MissingEpisodesShow: Decodable, Hashable, Sendable, Identifiable {
    public enum Status: String, Sendable {
        case complete, incomplete
        case notSure = "not_sure"
        case notFound = "not_found"
        case noEpisodeList = "no_episode_list"
        case lookupFailed = "lookup_failed"
        case unknown
    }

    public var title: String
    public var year: Int?
    public var tvmazeId: Int?
    public var tvmazeName: String?
    public var confidence: String?
    public var match: String?
    public var statusText: String
    public var message: String
    public var problem: String?
    public var have: Int
    public var totalAired: Int
    public var missingAired: Int
    public var seasons: [MissingSeason]
    public var upcoming: [MissingEpisode]
    public var unknownPresent: [UnknownPresentEpisode]
    public var specials: [MissingSpecial]
    public var possibleMatch: PossibleShowMatch?

    public var id: String { "\(title)|\(year.map(String.init) ?? "")|\(tvmazeId.map(String.init) ?? "")" }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        title = c.str("title") ?? String(localized: "Unknown show")
        year = c.int("year")
        tvmazeId = c.int("tvmaze_id")
        tvmazeName = c.str("tvmaze_name")
        confidence = c.str("confidence")
        match = c.str("match")
        statusText = c.str("status") ?? "unknown"
        message = c.str("message") ?? ""
        problem = c.str("problem")
        have = c.int("have") ?? 0
        totalAired = c.int("total_aired") ?? 0
        missingAired = c.int("missing_aired") ?? 0
        seasons = c.array("seasons")
        upcoming = c.array("upcoming")
        unknownPresent = c.array("unknown_present")
        specials = c.array("specials")
        possibleMatch = c.opt("possible_match", as: PossibleShowMatch.self)
    }

    public var status: Status { Status(rawValue: statusText) ?? .unknown }
    public var displayTitle: String { year.map { "\(title) (\($0))" } ?? title }
    /// Seasons that have at least one aired episode missing.
    public var seasonsWithGaps: [MissingSeason] { seasons.filter { !$0.missing.isEmpty } }
}

public struct MissingEpisodesSummary: Sendable, Equatable {
    public var shows = 0
    public var completeShows = 0
    public var missingAired = 0
    public var incompleteShows = 0
    public var matched = 0
    public var upcoming = 0
    public var unknownPresent = 0
    public var notSure = 0
    public var notFound = 0
    public var lookupFailed = 0
    public var specialsCounted = false

    public init() {}

    init(_ o: [String: JSONValue]) {
        shows = o["shows"]?.int ?? 0
        completeShows = o["complete_shows"]?.int ?? 0
        missingAired = o["missing_aired"]?.int ?? 0
        incompleteShows = o["incomplete_shows"]?.int ?? 0
        matched = o["matched"]?.int ?? 0
        upcoming = o["upcoming"]?.int ?? 0
        unknownPresent = o["unknown_present"]?.int ?? 0
        notSure = o["not_sure"]?.int ?? 0
        notFound = o["not_found"]?.int ?? 0
        lookupFailed = o["lookup_failed"]?.int ?? 0
        if case .bool(let b)? = o["specials_counted"] { specialsCounted = b }
    }
}

public struct MissingEpisodesReport: Decodable, Sendable {
    public static let fileName = "missing-episodes.json"
    public static let defaultCredit = String(localized: "Episode lists from TVmaze (https://www.tvmaze.com), CC BY-SA 4.0.")

    public var kind: String
    public var version: Int
    public var generatedAt: String
    public var today: String
    public var root: String?
    public var includeSpecials: Bool
    public var credit: String
    public var errors: [String]
    public var shows: [MissingEpisodesShow]
    public var summary: MissingEpisodesSummary

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        kind = c.str("kind") ?? "missing-episodes"
        version = c.int("version") ?? 1
        generatedAt = c.str("generated_at") ?? ""
        today = c.str("today") ?? ""
        root = c.str("root")
        includeSpecials = c.bool("include_specials") ?? false
        credit = c.str("credit") ?? Self.defaultCredit
        errors = c.strings("errors")
        shows = c.array("shows")
        summary = MissingEpisodesSummary(c.jsonObject("summary"))
    }

    public static func load(from url: URL) throws -> MissingEpisodesReport {
        let data = try Data(contentsOf: url, options: [.mappedIfSafe])
        return try JSONDecoder().decode(MissingEpisodesReport.self, from: data)
    }

    /// `missing-episodes.json` in a TV report folder.
    public static func url(inReport reportDir: URL) -> URL {
        reportDir.appendingPathComponent(fileName)
    }

    public var incompleteShows: [MissingEpisodesShow] { shows.filter { $0.status == .incomplete } }
    public var notSureShows: [MissingEpisodesShow] {
        shows.filter { [.notSure, .notFound, .noEpisodeList, .lookupFailed].contains($0.status) }
    }
    public var upcomingShows: [MissingEpisodesShow] { shows.filter { !$0.upcoming.isEmpty } }
    public var misnumberedShows: [MissingEpisodesShow] { shows.filter { !$0.unknownPresent.isEmpty } }

    /// Plain text for "Copy List": every missing episode, show by show, season by season.
    public func plainTextList() -> String {
        var lines: [String] = []
        for show in incompleteShows {
            lines.append(String(localized: "\(show.displayTitle): \(String(show.missingAired)) missing"))
            for season in show.seasonsWithGaps {
                lines.append("  \(season.label)")
                for ep in season.missing { lines.append("    " + ep.listLine) }
            }
            lines.append("")
        }
        if lines.isEmpty { lines.append(String(localized: "No missing episodes.")) }
        lines.append(credit)
        return lines.joined(separator: "\n")
    }
}

/// The sections of the Missing Episodes screen. One show can sit in several of them
/// (missing episodes, episodes not aired yet and files TVmaze does not know).
public enum MissingEpisodesSection: String, Sendable, CaseIterable {
    case missing, upcoming, misnumbered, notSure
}

/// One show in one section of the Missing Episodes screen. Its id includes the section:
/// the screen is one List, and a show that appears in two sections under the same id
/// made SwiftUI reuse the first row (every section showed "506 missing · have 0 of 506").
public struct MissingEpisodesRow: Identifiable, Hashable, Sendable {
    public let section: MissingEpisodesSection
    public let show: MissingEpisodesShow

    public init(section: MissingEpisodesSection, show: MissingEpisodesShow) {
        self.section = section
        self.show = show
    }

    public var id: String { "\(section.rawValue)|\(show.id)" }

    /// The short text at the right of the row.
    public var detail: String {
        switch section {
        case .missing:
            return String(localized: "\(show.missingAired.formatted()) missing · have \(show.have.formatted()) of \(show.totalAired.formatted())")
        case .upcoming:
            return String(localized: "\(show.upcoming.count.formatted()) coming up")
        case .misnumbered:
            return String(localized: "\(show.unknownPresent.count.formatted()) to check")
        case .notSure:
            return show.message
        }
    }

    /// An id for a nested row (a season or an episode) that is unique in the whole List.
    public func childID(_ child: String) -> String { "\(id)|\(child)" }
}

extension MissingEpisodesReport {
    /// The shows of one section, each with a section-scoped id.
    public func rows(in section: MissingEpisodesSection) -> [MissingEpisodesRow] {
        let list: [MissingEpisodesShow]
        switch section {
        case .missing: list = incompleteShows
        case .upcoming: list = upcomingShows
        case .misnumbered: list = misnumberedShows
        case .notSure: list = notSureShows
        }
        return list.map { MissingEpisodesRow(section: section, show: $0) }
    }
}
