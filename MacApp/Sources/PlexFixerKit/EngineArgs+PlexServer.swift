import Foundation

/// The media server Media Fixer can ask to rescan after a fix
/// (`python3 -B -m plexfixer.plexserver ... --server <kind>`).
public enum MediaServerKind: String, CaseIterable, Codable, Sendable, Identifiable {
    case plex, jellyfin, emby, kodi
    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .plex: return "Plex"
        case .jellyfin: return "Jellyfin"
        case .emby: return "Emby"
        case .kodi: return "Kodi"
        }
    }

    public var defaultPort: Int {
        switch self {
        case .plex: return 32400
        case .jellyfin, .emby: return 8096
        case .kodi: return 8080
        }
    }

    /// Example address for the text field's placeholder.
    public var exampleURL: String { "http://192.168.1.20:\(defaultPort)" }

    /// What the secret is called in this server's own words.
    public var secretLabel: String {
        switch self {
        case .plex: return String(localized: "Plex token")
        case .jellyfin, .emby: return String(localized: "API key")
        case .kodi: return String(localized: "Password")
        }
    }

    /// Kodi works without a password unless one is set in Kodi; the others need their secret.
    public var needsSecret: Bool { self != .kodi }
    /// Only Kodi has a user name.
    public var hasUser: Bool { self == .kodi }
    /// Only Plex keeps a library trash and can rescan single folders.
    public var hasTrash: Bool { self == .plex }

    /// The server that fits the "Optimize for" choice (Plex for Infuse / generic).
    public init(target: MediaTarget) {
        switch target {
        case .jellyfin: self = .jellyfin
        case .emby: self = .emby
        case .kodi: self = .kodi
        case .plex, .infuse, .generic: self = .plex
        }
    }
}

/// Environment variables the engine reads the secrets from. Secrets are only
/// ever passed this way: never in arguments (EngineArgs.shellLine is logged).
public enum MediaServerEnv {
    public static let plexToken = "PLEXFIXER_PLEX_TOKEN"
    public static let plexURL = "PLEXFIXER_PLEX_URL"
    public static let apiKey = "PLEXFIXER_MEDIASERVER_KEY"
    public static let serverURL = "PLEXFIXER_MEDIASERVER_URL"
    public static let kodiUser = "PLEXFIXER_KODI_USER"
    public static let kodiPassword = "PLEXFIXER_KODI_PASSWORD"
    static let all = [plexToken, plexURL, apiKey, serverURL, kodiUser, kodiPassword]
}

extension EngineArgs {
    public static let mediaServerModule = "plexfixer.plexserver"

    /// `-B -m plexfixer.plexserver check --server K [--url U] --json`
    public static func mediaServerCheck(kind: MediaServerKind, url: String?) -> [String] {
        mediaServerBase("check", kind: kind, url: url) + ["--json"]
    }

    /// `-B -m plexfixer.plexserver sections --server K [--url U] --json`
    public static func mediaServerSections(kind: MediaServerKind, url: String?) -> [String] {
        mediaServerBase("sections", kind: kind, url: url) + ["--json"]
    }

    /// `-B -m plexfixer.plexserver refresh <library> --server K [--url U] --type movie|show
    /// [--path SUB]... [--empty-trash] --json`. Sub-folders are relative to the library
    /// (Plex rescans only those; the other servers rescan everything).
    public static func mediaServerRefresh(kind: MediaServerKind, url: String?, library: String,
                                          type: LibraryType, changedSubpaths: [String] = [],
                                          emptyTrash: Bool = false) -> [String] {
        var a = ["-B", "-m", mediaServerModule, "refresh", library]
        a += serverAndURL(kind: kind, url: url)
        a += ["--type", type == .movies ? "movie" : "show"]
        var seen = Set<String>()
        for p in changedSubpaths {
            let t = p.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !t.isEmpty, seen.insert(t).inserted else { continue }
            a += ["--path", t]
        }
        if emptyTrash && kind.hasTrash { a.append("--empty-trash") }
        a.append("--json")
        return a
    }

    /// The environment for a plexserver run: `base` (EngineLocator.environment) with
    /// any inherited media-server variables removed and this server's secrets added.
    public static func mediaServerEnvironment(base: [String: String], kind: MediaServerKind,
                                              secret: String?, user: String? = nil) -> [String: String] {
        var env = base
        for k in MediaServerEnv.all { env.removeValue(forKey: k) }
        let s = secret?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let u = user?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        switch kind {
        case .plex:
            if !s.isEmpty { env[MediaServerEnv.plexToken] = s }
        case .jellyfin, .emby:
            if !s.isEmpty { env[MediaServerEnv.apiKey] = s }
        case .kodi:
            if !u.isEmpty { env[MediaServerEnv.kodiUser] = u }
            // Kodi passwords may start or end with spaces: pass them as typed.
            if let secret, !secret.isEmpty { env[MediaServerEnv.kodiPassword] = secret }
        }
        return env
    }

    private static func mediaServerBase(_ command: String, kind: MediaServerKind, url: String?) -> [String] {
        ["-B", "-m", mediaServerModule, command] + serverAndURL(kind: kind, url: url)
    }

    private static func serverAndURL(kind: MediaServerKind, url: String?) -> [String] {
        var a = ["--server", kind.rawValue]
        if let u = url?.trimmingCharacters(in: .whitespacesAndNewlines), !u.isEmpty { a += ["--url", u] }
        return a
    }
}

/// The one JSON object `plexfixer.plexserver ... --json` prints (success or failure).
public struct MediaServerResult: Decodable, Sendable, Equatable {
    public struct Library: Decodable, Sendable, Equatable {
        public var key: String
        public var title: String
        public var type: String
        public var locations: [String]
        enum CodingKeys: String, CodingKey { case key, title, type, locations }
        public init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            key = (try? c.decode(String.self, forKey: .key)) ?? ""
            title = (try? c.decode(String.self, forKey: .title)) ?? ""
            type = (try? c.decode(String.self, forKey: .type)) ?? ""
            locations = (try? c.decode([String].self, forKey: .locations)) ?? []
        }
    }

    public var ok: Bool
    public var command: String?
    public var error: String?           // "auth", "no_token", "not_found", "no_section", ...
    public var exit: Int?
    public var message: String
    public var url: String?
    public var serverKind: String?
    public var serverName: String?
    public var discovered: Bool?
    public var tokenSet: Bool?
    public var tokenOK: Bool?
    public var sections: [Library]
    public var section: Library?
    public var scanFinished: Bool?
    public var trashEmptied: Bool?
    public var wholeLibrary: Bool?

    enum CodingKeys: String, CodingKey {
        case ok, command, error, exit, message, url, discovered, sections, section
        case serverKind = "server_kind", serverName = "server_name"
        case tokenSet = "token_set", tokenOK = "token_ok"
        case scanFinished = "scan_finished", trashEmptied = "trash_emptied", wholeLibrary = "whole_library"
    }

    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        ok = (try? c.decode(Bool.self, forKey: .ok)) ?? false
        command = try? c.decode(String.self, forKey: .command)
        error = try? c.decode(String.self, forKey: .error)
        exit = try? c.decode(Int.self, forKey: .exit)
        message = (try? c.decode(String.self, forKey: .message)) ?? ""
        // "url" is a string; "server" is a string for refresh and a dict for check, so it is not read.
        url = try? c.decode(String.self, forKey: .url)
        serverKind = try? c.decode(String.self, forKey: .serverKind)
        serverName = try? c.decode(String.self, forKey: .serverName)
        discovered = try? c.decode(Bool.self, forKey: .discovered)
        tokenSet = try? c.decode(Bool.self, forKey: .tokenSet)
        tokenOK = try? c.decode(Bool.self, forKey: .tokenOK)
        sections = (try? c.decode([Library].self, forKey: .sections)) ?? []
        section = try? c.decode(Library.self, forKey: .section)
        scanFinished = try? c.decode(Bool.self, forKey: .scanFinished)
        trashEmptied = try? c.decode(Bool.self, forKey: .trashEmptied)
        wholeLibrary = try? c.decode(Bool.self, forKey: .wholeLibrary)
    }

    public init(failure message: String, error: String = "unexpected") {
        ok = false
        self.error = error
        self.message = message
        sections = []
    }

    /// The last line of stdout that decodes as a result (the engine prints exactly one).
    public static func parse(stdout: String) -> MediaServerResult? {
        for line in stdout.split(whereSeparator: \.isNewline).reversed() {
            let t = line.trimmingCharacters(in: .whitespaces)
            guard t.hasPrefix("{"),
                  let r = try? JSONDecoder().decode(MediaServerResult.self, from: Data(t.utf8)) else { continue }
            return r
        }
        return nil
    }

    /// The token / key / password was refused or is missing.
    public var isAuthProblem: Bool { ["auth", "forbidden", "no_token"].contains(error ?? "") }
}

/// Runs one plexserver command with a time limit and reads its JSON answer.
/// Uses QuickRun, which logs nothing; the secret only travels in `environment`.
public enum MediaServerRunner {
    public static func run(python: URL, arguments: [String], environment: [String: String],
                           timeout: TimeInterval) -> MediaServerResult {
        let out = QuickRun.run(python.path, arguments, environment: environment, timeout: timeout)
        if out.status == -2 {
            return MediaServerResult(failure: String(localized: "The media server did not answer in time."), error: "timeout")
        }
        if let r = MediaServerResult.parse(stdout: out.stdout) { return r }
        let tail = out.stderr.split(whereSeparator: \.isNewline).suffix(3).joined(separator: " ")
        return MediaServerResult(failure: tail.isEmpty ? String(localized: "The rescan helper did not answer (exit \(String(out.status))).") : tail)
    }
}
