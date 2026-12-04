import Foundation

// The JSON lines the engine prints on stdout with --json-progress
// (see the engine README). One object per line:
//   {"event":"phase","phase":"scan","message":"Reading the folders"}
//   {"event":"progress","phase":"probe","done":120,"total":1653,"message":"..."}
//   {"event":"log","level":"info","message":"..."}
//   {"event":"done","command":"scan","exit":0,"report_dir":...,"plan":...,"summary":{...}}
//   {"event":"error","command":"scan","exit":2,"message":"plain English"}

public struct PreviewItem: Decodable, Hashable, Sendable, Identifiable {
    public var id: Int = 0
    public var src: String
    public var dst: String?
    public var reason: String
    public var category: String
    public var sizeBytes: Int64

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        src = c.str("src") ?? ""
        dst = c.str("dst")
        reason = c.str("reason") ?? ""
        category = c.str("category") ?? ""
        sizeBytes = c.int64("size_bytes") ?? 0
    }

    public init(src: String, dst: String?, reason: String, category: String, sizeBytes: Int64) {
        self.src = src; self.dst = dst; self.reason = reason; self.category = category; self.sizeBytes = sizeBytes
    }
}

public struct DoneEvent: Decodable, Hashable, Sendable {
    public var command: String?
    public var exit: Int?
    public var reportDir: String?
    public var plan: String?
    public var report: String?
    public var result: String?
    public var runDir: String?
    public var journal: String?
    public var preview: Bool
    public var previewItems: [PreviewItem]
    public var summary: [String: JSONValue]
    /// Every key of the event, for fields the app does not know yet.
    public var raw: [String: JSONValue]

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: AnyKey.self)
        command = c.str("command")
        exit = c.int("exit")
        reportDir = c.str("report_dir")
        plan = c.str("plan") ?? c.str("tv_plan")
        report = c.str("report")
        result = c.str("result")
        runDir = c.str("run_dir")
        journal = c.str("journal")
        preview = c.bool("preview") ?? false
        var items: [PreviewItem] = c.array("preview_items")
        for i in items.indices { items[i].id = i }
        previewItems = items
        summary = c.jsonObject("summary")
        raw = (try? decoder.singleValueContainer().decode([String: JSONValue].self)) ?? [:]
    }

    public init(command: String? = nil, exit: Int? = 0) {
        self.command = command; self.exit = exit; preview = false; previewItems = []; summary = [:]; raw = [:]
    }
}

public enum EngineEvent: Equatable, Sendable {
    case phase(phase: String, message: String?)
    case progress(phase: String?, done: Int, total: Int, message: String?)
    case log(level: String, message: String)
    case done(DoneEvent)
    case error(command: String?, exit: Int?, message: String)
    /// A JSON object with an event name the app does not know.
    case unknown(name: String)
    /// A line that is not JSON at all (older engine, or a stray print).
    case text(String)
}

public enum EventParser {
    /// Parses one stdout line. Returns nil for an empty line.
    public static func parse(line rawLine: String) -> EngineEvent? {
        let line = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !line.isEmpty else { return nil }
        guard line.hasPrefix("{"), let data = line.data(using: .utf8) else { return .text(line) }
        return parse(data: data) ?? .text(line)
    }

    /// Parses one line's bytes (no newline). nil when it is not a JSON object.
    public static func parse(data: Data) -> EngineEvent? {
        guard let obj = try? JSONDecoder().decode([String: JSONValue].self, from: data) else { return nil }
        let name = (obj["event"]?.string ?? obj["type"]?.string ?? "").lowercased()
        let message = obj["message"]?.string
        switch name {
        case "phase":
            return .phase(phase: obj["phase"]?.string ?? "", message: message)
        case "progress":
            return .progress(phase: obj["phase"]?.string,
                             done: obj["done"]?.int ?? 0,
                             total: obj["total"]?.int ?? 0,
                             message: message)
        case "log":
            return .log(level: (obj["level"]?.string ?? "info").lowercased(), message: message ?? "")
        case "done":
            if let ev = try? JSONDecoder().decode(DoneEvent.self, from: data) { return .done(ev) }
            return .done(DoneEvent(command: obj["command"]?.string, exit: obj["exit"]?.int))
        case "error":
            return .error(command: obj["command"]?.string, exit: obj["exit"]?.int,
                          message: message ?? String(localized: "Something went wrong."))
        default:
            return .unknown(name: name)
        }
    }

    /// Splits a byte buffer into complete lines. Returns the lines and keeps
    /// the unfinished tail in `buffer`. One pass over the buffer (memchr) and
    /// one removal at the end, so a very long line costs linear time.
    public static func takeLines(from buffer: inout Data) -> [Data] {
        var scanned = 0
        return takeLines(from: &buffer, scannedUpTo: &scanned)
    }

    /// Like `takeLines(from:)`, but skips the first `scanned` bytes, which an
    /// earlier call already searched without finding a newline. On return
    /// `scanned` is the length of the kept tail (all of it searched), so a
    /// 6 MB line that arrives in small chunks is still searched only once.
    public static func takeLines(from buffer: inout Data, scannedUpTo scanned: inout Int) -> [Data] {
        var lines: [Data] = []
        let count = buffer.count
        guard count > 0 else { scanned = 0; return lines }
        var consumed = 0
        buffer.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
            guard let base = raw.baseAddress else { return }
            var lineStart = 0
            var pos = min(max(scanned, 0), count)
            while pos < count {
                guard let hit = memchr(base + pos, 0x0A, count - pos) else { break }
                let nl = base.distance(to: UnsafeRawPointer(hit))
                var end = nl
                if end > lineStart && raw[end - 1] == 0x0D { end -= 1 }
                lines.append(Data(bytes: base + lineStart, count: end - lineStart))
                lineStart = nl + 1
                pos = lineStart
            }
            consumed = lineStart
        }
        if consumed > 0 {
            let start = buffer.startIndex
            buffer.removeSubrange(start..<(start + consumed))
        }
        scanned = buffer.count
        return lines
    }
}

/// Collects stdout chunks and hands back complete lines, remembering how far
/// it has already looked for a newline.
public struct LineSplitter {
    public private(set) var buffer = Data()
    private var scanned = 0

    public init() {}

    /// Adds a chunk and returns every line it completes (without the newline).
    public mutating func append(_ chunk: Data) -> [Data] {
        buffer.append(chunk)
        return EventParser.takeLines(from: &buffer, scannedUpTo: &scanned)
    }

    /// The unfinished last line at EOF, if any.
    public mutating func finish() -> Data? {
        defer { buffer = Data(); scanned = 0 }
        return buffer.isEmpty ? nil : buffer
    }
}

/// Plain-English names for the engine's phases.
public enum PhaseNames {
    public static func title(for phase: String) -> String {
        switch phase.lowercased() {
        case "scan": return String(localized: "Reading your folders")
        case "probe": return String(localized: "Checking each video file")
        case "identify": return String(localized: "Working out which movie is which")
        case "online": return String(localized: "Looking things up online")
        case "plan": return String(localized: "Planning the tidy-up")
        case "report": return String(localized: "Writing the report")
        case "apply": return String(localized: "Moving files to the holding folder")
        case "tidy": return String(localized: "Renaming and organizing")
        case "undo": return String(localized: "Putting things back")
        case "history": return String(localized: "Looking for past changes")
        case "episodes": return String(localized: "Matching episodes")
        case "": return String(localized: "Working")
        default: return phase.prefix(1).uppercased() + phase.dropFirst()
        }
    }

    public static func symbol(for phase: String) -> String {
        switch phase.lowercased() {
        case "scan": return "folder.badge.gearshape"
        case "probe": return "film.stack"
        case "identify": return "person.text.rectangle"
        case "online": return "globe"
        case "plan": return "list.bullet.clipboard"
        case "report": return "doc.richtext"
        case "apply": return "tray.and.arrow.down"
        case "tidy": return "wand.and.stars"
        case "undo": return "arrow.uturn.backward"
        default: return "gearshape.2"
        }
    }
}
