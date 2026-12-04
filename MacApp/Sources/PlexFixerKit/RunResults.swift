import Foundation

/// One run listed by `python3 -B -m plexfixer history <library> --json`:
/// `[{"run_dir","kind":"cleanup|tidy|tv","created_at","items","bytes","undone":bool,"journal"}]`
public struct HistoryRun: Decodable, Hashable, Sendable, Identifiable {
    public var runDir: String
    public var kind: String
    public var createdAt: String
    public var items: Int
    public var bytes: Int64
    public var undone: Bool
    public var journal: String?
    /// Extra counts some kinds give: tidy "movies"/"renamed"/"parked", split "shows",
    /// intake "movies", nfo "files". 0 when the engine did not say.
    public var movies: Int = 0
    public var renamed: Int = 0
    public var parked: Int = 0
    public var shows: Int = 0
    public var undoneItems: Int = 0
    /// Set when the run's undo list could not be read.
    public var problem: String?
    public var id: String { runDir }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        runDir = c.str("run_dir") ?? ""
        kind = (c.str("kind") ?? "cleanup").lowercased()
        createdAt = c.str("created_at") ?? ""
        items = c.int("items") ?? 0
        bytes = c.int64("bytes") ?? 0
        undone = c.bool("undone") ?? false
        journal = c.str("journal")
        movies = c.int("movies") ?? 0
        renamed = c.int("renamed") ?? 0
        parked = c.int("parked") ?? 0
        shows = c.int("shows") ?? 0
        undoneItems = c.int("undone_items") ?? 0
        problem = c.str("problem")
    }

    public init(runDir: String, kind: String, createdAt: String, items: Int, bytes: Int64, undone: Bool) {
        self.runDir = runDir; self.kind = kind; self.createdAt = createdAt
        self.items = items; self.bytes = bytes; self.undone = undone
    }

    public var isTV: Bool { kind == "tv" || runDir.hasSuffix(" tv") }

    public var kindTitle: String {
        switch kind {
        case "tidy": return String(localized: "Rename & organize")
        case "tv": return String(localized: "TV shows clean-up")
        case "artwork": return String(localized: "Artwork download")
        case "split": return String(localized: "Moved TV shows out")
        case "intake": return String(localized: "Added new downloads")
        case "nfo": return String(localized: "Wrote info files")
        default: return String(localized: "Clean-up")
        }
    }

    /// The engine module whose `undo` puts this run back.
    public var undoModule: String { EngineArgs.undoModule(kind: kind, runDir: runDir) }

    /// The run's folder name ("2026-11-09_12-38-00 tidy"), shown as help text.
    public var folderName: String { (runDir as NSString).lastPathComponent }

    /// A plain-English line for what the run did: "Renamed 28 movies",
    /// "Moved 15 items to the holding folder". Falls back to `kindTitle`.
    public var friendlyTitle: String {
        // Singular and plural are whole sentences, so each language can word them its own way.
        func pick(_ count: Int, _ one: String, _ many: String) -> String { count == 1 ? one : many }
        switch kind {
        case "tidy":
            let count = movies > 0 ? movies : (renamed > 0 ? renamed : items)
            guard count > 0 || parked > 0 else { return kindTitle }
            let c = count.formatted(), p = parked.formatted()
            if count > 0 && parked > 0 {
                let renamedText = pick(count, String(localized: "Renamed 1 movie"), String(localized: "Renamed \(c) movies"))
                return pick(parked, String(localized: "\(renamedText), moved 1 item to the holding folder"),
                            String(localized: "\(renamedText), moved \(p) items to the holding folder"))
            }
            if count > 0 { return pick(count, String(localized: "Renamed 1 movie"), String(localized: "Renamed \(c) movies")) }
            return pick(parked, String(localized: "Moved 1 item to the holding folder"), String(localized: "Moved \(p) items to the holding folder"))
        case "split":
            let count = shows > 0 ? shows : items, c = count.formatted()
            return count > 0 ? pick(count, String(localized: "Moved 1 TV show out"), String(localized: "Moved \(c) TV shows out")) : kindTitle
        case "intake":
            let count = movies > 0 ? movies : items, c = count.formatted()
            return count > 0 ? pick(count, String(localized: "Added 1 new movie"), String(localized: "Added \(c) new movies")) : kindTitle
        case "nfo":
            let c = items.formatted()
            return items > 0 ? pick(items, String(localized: "Wrote 1 info file"), String(localized: "Wrote \(c) info files")) : kindTitle
        case "artwork":
            let c = items.formatted()
            return items > 0 ? pick(items, String(localized: "Saved 1 artwork file"), String(localized: "Saved \(c) artwork files")) : kindTitle
        case "tv":
            let c = items.formatted()
            return items > 0 ? pick(items, String(localized: "Cleaned up 1 TV item"), String(localized: "Cleaned up \(c) TV items")) : kindTitle
        default:
            let c = items.formatted()
            return items > 0 ? pick(items, String(localized: "Moved 1 item to the holding folder"), String(localized: "Moved \(c) items to the holding folder")) : kindTitle
        }
    }

    /// Whether the size is worth showing: a tidy-up mostly renames in place, so its
    /// byte count says little.
    public var showsSize: Bool { kind != "tidy" && bytes > 0 }

    public var date: Date? { DateParsing.parse(createdAt) ?? DateParsing.parseStamp((runDir as NSString).lastPathComponent) }

    /// Decodes the history output (one JSON array). Tolerates a leading log line.
    public static func decodeList(_ data: Data) -> [HistoryRun]? {
        if let runs = try? JSONDecoder().decode(LossyList<HistoryRun>.self, from: data) { return runs.items }
        // Maybe several lines: find the one holding the array.
        for line in data.split(separator: 0x0A) where line.first == UInt8(ascii: "[") {
            if let runs = try? JSONDecoder().decode(LossyList<HistoryRun>.self, from: Data(line)) { return runs.items }
        }
        return nil
    }
}

/// A top-level JSON array whose broken elements are skipped.
public struct LossyList<T: Decodable>: Decodable {
    public var items: [T]
    public init(from decoder: Decoder) throws {
        var u = try decoder.unkeyedContainer()
        var out: [T] = []
        while !u.isAtEnd {
            if let v = try? u.decode(T.self) { out.append(v) } else if (try? u.decode(SkipValue.self)) == nil { break }
        }
        items = out
    }
}

/// What a finished apply / tidy / undo run did, from its result JSON file
/// (apply-result.json, tidy-result.json) and/or its `done` event.
public struct RunOutcome: Sendable, Equatable {
    public enum Kind: String, Sendable { case cleanup, tidy, undo, tv }
    public var kind: Kind
    public var moved: Int = 0           // clean-up: items moved to holding
    public var movedBytes: Int64 = 0
    public var renamed: Int = 0         // tidy: files renamed
    public var moviesTidied: Int = 0
    public var foldersMade: Int = 0
    public var putBack: Int = 0         // undo
    /// undo: how many items could not be put back (problems, failed, left alone).
    public var problems: Int = 0
    /// undo: false when the payload carried no count at all, so nothing is known.
    public var sawUndoCounts: Bool = false
    public var failed: [String] = []    // plain lines "path (reason)"
    public var skipped: Int = 0
    public var unsure: Int = 0
    public var leftAsTheyAre: Int = 0
    public var interrupted: Bool = false
    public var runDir: String?
    public var journal: String?

    public init(kind: Kind) { self.kind = kind }

    /// Reads apply-result.json / tidy-result.json (any shape; known keys are picked out).
    public static func from(resultFile url: URL, kind: Kind) -> RunOutcome? {
        guard let data = try? Data(contentsOf: url),
              let obj = try? JSONDecoder().decode([String: JSONValue].self, from: data) else { return nil }
        return from(object: obj, kind: kind)
    }

    public static func from(object obj: [String: JSONValue], kind: Kind) -> RunOutcome {
        var o = RunOutcome(kind: kind)
        // A done event carries its counts under "summary"; a result file has them at the top.
        // Only undo reads it there: the other kinds always kept their counts at the top.
        let nested = kind == .undo ? (obj["summary"]?.object ?? [:]) : [:]
        func value(_ key: String) -> JSONValue? {
            if let v = obj[key], !v.isNull { return v }
            if let v = nested[key], !v.isNull { return v }
            return nil
        }
        func count(_ key: String) -> Int? {
            guard let v = value(key) else { return nil }
            if let a = v.array { return a.count }
            if let d = v.object { return d.count }
            if case .bool = v { return nil }
            return v.int
        }
        func list(_ key: String) -> [JSONValue]? {
            obj[key]?.array ?? nested[key]?.array
        }
        func line(_ item: JSONValue) -> String {
            if let s = item.string { return s }
            let src = item["src"]?.string ?? item["path"]?.string ?? item["relpath"]?.string
                ?? item["rel"]?.string ?? item["unit_id"]?.string ?? String(localized: "an item")
            if let why = item["reason"]?.string, !why.isEmpty { return "\(src) (\(why))" }
            return src
        }
        o.moved = count("moved") ?? 0
        o.movedBytes = obj["moved_bytes"]?.int64 ?? obj["header"]?["bytes"]?.int64 ?? 0
        o.renamed = count("renamed") ?? 0
        o.moviesTidied = count("movies_tidied") ?? 0
        o.foldersMade = count("folders_made") ?? 0
        o.skipped = count("skipped") ?? 0
        o.unsure = count("unsure") ?? 0
        o.leftAsTheyAre = count("movies_left_as_they_are") ?? 0
        // tv-apply-result.json: "moved" counts renames AND moves to holding.
        if let held = obj["to_holding"]?.int {
            let total = obj["moved"]?.int ?? 0
            o.moved = held
            o.renamed = max(0, total - held)
            o.movedBytes = obj["bytes_to_holding"]?.int64 ?? o.movedBytes
        }
        o.interrupted = obj["interrupted"]?.bool ?? false
        o.runDir = obj["run_dir"]?.string ?? obj["header"]?["run_dir"]?.string
        o.journal = obj["journal"]?.string

        if kind == .undo {
            // Each undo kind names its count differently: split/apply "put_back"/"restored",
            // tidy "renamed_back", intake "moved_back", artwork and info files "moved".
            let backKeys = ["put_back", "restored", "undone", "renamed_back", "moved_back", "moved"]
            let backCounts = backKeys.compactMap { count($0) }
            o.putBack = backCounts.first ?? 0
            // The same items can be both counted and listed ("problems": 2 next to
            // "skipped_items": [...]), so each pair counts once.
            let notBack = max(count("problems") ?? 0, count("skipped_items") ?? 0)
                + max(count("failed") ?? 0, count("failed_items") ?? 0)
                + (count("left_alone") ?? 0)
                + max(count("stays") ?? 0, count("stays_items") ?? 0)
            o.problems = notBack
            o.sawUndoCounts = !backCounts.isEmpty || notBack > 0
                || ["steps", "files", "items", "problems", "failed"].contains { count($0) != nil }
            var lines: [String] = []
            for key in [["skipped_items", "problems"], ["failed_items", "failed"], ["left_alone"], ["stays_items"]] {
                if let items = key.lazy.compactMap({ list($0) }).first { lines += items.map(line) }
            }
            o.failed = lines
        } else {
            o.putBack = count("put_back") ?? count("restored") ?? count("undone") ?? 0
            if let failed = obj["failed"]?.array ?? obj["failed_items"]?.array {
                o.failed = failed.map(line)
            }
        }
        return o
    }

    public var headline: String {
        switch kind {
        case .cleanup, .tv:
            if moved == 0 && renamed == 0 { return String(localized: "Nothing needed to be moved.") }
            let size = Format.bytes(movedBytes), m = moved.formatted(), r = renamed.formatted()
            let movedText = moved == 1 ? String(localized: "Moved 1 item (\(size)) to the holding folder")
                : String(localized: "Moved \(m) items (\(size)) to the holding folder")
            let renamedText = renamed == 1 ? String(localized: "renamed 1 file") : String(localized: "renamed \(r) files")
            if moved > 0 && renamed > 0 { return String(localized: "\(movedText), \(renamedText).") }
            return String(localized: "\(moved > 0 ? movedText : renamedText).")
        case .tidy:
            if renamed == 0 && moviesTidied == 0 { return String(localized: "Nothing needed renaming.") }
            let t = moviesTidied.formatted(), r = renamed.formatted()
            return moviesTidied == 1 ? String(localized: "Tidied 1 movie (\(r) files renamed).")
                : String(localized: "Tidied \(t) movies (\(r) files renamed).")
        case .undo:
            let items = putBack == 1 ? String(localized: "1 item") : String(localized: "\(putBack.formatted()) items")
            if problems > 0 || !failed.isEmpty {
                let n = max(problems, failed.count)
                let notBack = n == 1 ? String(localized: "1 item could not be put back")
                    : String(localized: "\(n.formatted()) items could not be put back")
                return putBack > 0 ? String(localized: "Put back \(items), but \(notBack).") : String(localized: "Nothing was put back: \(notBack).")
            }
            if interrupted { return String(localized: "Put back \(items) before it was stopped.") }
            if putBack > 0 { return String(localized: "Put back \(items). Everything from that run is back in place.") }
            if sawUndoCounts { return String(localized: "Nothing needed to be put back. Everything from that run was already in place.") }
            return String(localized: "The undo finished, but Media Fixer could not tell what was put back. Check the folder before deleting anything.")
        }
    }
}

public enum DateParsing {
    static let iso: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    static let local: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()

    static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd_HH-mm-ss"
        return f
    }()

    /// "2026-11-09T13:22:51-05:00" or "2026-11-09T13:36:54".
    public static func parse(_ text: String) -> Date? {
        guard !text.isEmpty else { return nil }
        if let d = iso.date(from: text) { return d }
        return local.date(from: String(text.prefix(19)))
    }

    /// A folder name such as "2026-11-09_13-36-54 cleanup".
    public static func parseStamp(_ name: String) -> Date? {
        guard name.count >= 19 else { return nil }
        return stamp.date(from: String(name.prefix(19)))
    }

    public static func folderStamp(_ date: Date = Date()) -> String {
        stamp.string(from: date)
    }
}
