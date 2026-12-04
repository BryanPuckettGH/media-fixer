import Foundation
import Observation
import PlexFixerKit
import Security

/// "Connect to my media server": where the user's Plex / Jellyfin / Emby / Kodi
/// server is, and asking it to rescan after a fix.
///
/// The address and choices live in UserDefaults; the token / API key / Kodi
/// password lives only in the Keychain and reaches the engine only through its
/// environment (never in arguments, which are logged, and never in config files).
@MainActor
@Observable
final class MediaServerStore {
    static let shared = MediaServerStore()

    enum Key {
        static let enabled = "mediaServer.enabled"          // Bool, default false
        static let kind = "mediaServer.kind"                // plex | jellyfin | emby | kodi
        static let url = "mediaServer.url"                  // String ("" = a server on this Mac)
        static let kodiUser = "mediaServer.kodiUser"        // String
        static let autoRefresh = "mediaServer.autoRefresh"  // Bool, default true
    }

    nonisolated static let keychainService = "com.southfloridamedia.mediafixer.mediaserver"

    enum Status: Equatable {
        case idle
        case working(String)
        case succeeded(String)
        case failed(String)

        var isWorking: Bool { if case .working = self { return true } else { return false } }
    }

    // Saved choices
    var enabled: Bool { didSet { defaults.set(enabled, forKey: Key.enabled) } }
    var kind: MediaServerKind {
        didSet {
            guard kind != oldValue else { return }
            defaults.set(kind.rawValue, forKey: Key.kind)
            hasSecret = keychain.exists(account: kind.rawValue)
            connection = .idle
            resetRefresh()
        }
    }
    var url: String { didSet { defaults.set(url.trimmingCharacters(in: .whitespacesAndNewlines), forKey: Key.url) } }
    var kodiUser: String { didSet { defaults.set(kodiUser, forKey: Key.kodiUser) } }
    var autoRefresh: Bool { didSet { defaults.set(autoRefresh, forKey: Key.autoRefresh) } }

    /// A secret for the current kind is in the Keychain (its value is never kept here).
    private(set) var hasSecret: Bool

    // What happened
    private(set) var connection: Status = .idle
    private(set) var refresh: Status = .idle
    /// The library of the last successful rescan; "Empty Trash in Plex" is offered only then.
    private(set) var lastRefreshed: (library: URL, type: LibraryType)?
    private(set) var trash: Status = .idle
    /// Bumped by every rescan request and every new run: an answer that comes back after
    /// a newer request (or after a new run started) is dropped, so the outcome sheet never
    /// shows an older run's rescan status or offers "Empty Trash in Plex" for it.
    @ObservationIgnored private(set) var generation = 0

    /// Where the engine is (set by the app once setup has found Python).
    @ObservationIgnored private var paths: EnginePaths?
    @ObservationIgnored private var home: URL?
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let keychain: Keychain

    init(defaults: UserDefaults = .standard, keychainService: String = MediaServerStore.keychainService) {
        self.defaults = defaults
        keychain = Keychain(service: keychainService)
        enabled = defaults.object(forKey: Key.enabled) == nil ? false : defaults.bool(forKey: Key.enabled)
        let k = defaults.string(forKey: Key.kind).flatMap(MediaServerKind.init(rawValue:))
            ?? MediaServerKind(target: MediaTarget.current(defaults))
        kind = k
        url = defaults.string(forKey: Key.url) ?? ""
        kodiUser = defaults.string(forKey: Key.kodiUser) ?? ""
        autoRefresh = defaults.object(forKey: Key.autoRefresh) == nil ? true : defaults.bool(forKey: Key.autoRefresh)
        hasSecret = keychain.exists(account: k.rawValue)
    }

    /// Tells the store where Python and the data folder are.
    func attach(paths: EnginePaths?, home: URL) {
        self.paths = paths
        self.home = home
    }

    // MARK: - State for the UI

    /// Turned on and has what this server needs to rescan.
    var isConfigured: Bool { enabled && (hasSecret || !kind.needsSecret) }
    /// AppModel rescans by itself after each successful fix when this is true.
    var shouldAutoRefresh: Bool { isConfigured && autoRefresh }
    var serverName: String { kind.title }
    /// "Empty Trash in Plex" is offered only after a rescan of a Plex library succeeded.
    var canEmptyTrash: Bool {
        guard kind.hasTrash, lastRefreshed != nil, case .succeeded = refresh else { return false }
        return !trash.isWorking
    }

    static let emptyTrashWarning = String(localized: "Do this only after your movies show up in Plex again. Plex forgets items whose files it cannot find, together with their watch history. If a drive is unplugged or still waking up, those movies would be forgotten too.")

    // MARK: - Secret (Keychain)

    /// Saves (or, when empty, removes) the secret for the current server kind.
    @discardableResult
    func saveSecret(_ value: String) -> Bool {
        let trimmed = kind == .kodi ? value : value.trimmingCharacters(in: .whitespacesAndNewlines)
        let ok = trimmed.isEmpty ? keychain.delete(account: kind.rawValue) : keychain.set(trimmed, account: kind.rawValue)
        hasSecret = keychain.exists(account: kind.rawValue)
        connection = .idle
        return ok
    }

    func removeSecret() { saveSecret("") }

    // MARK: - Actions

    /// "Test Connection": runs `plexserver check`.
    func testConnection() async {
        guard let ctx = context() else {
            connection = .failed(String(localized: "Media Fixer is still getting ready. Try again in a moment."))
            return
        }
        connection = .working(String(localized: "Looking for \(serverName)…"))
        let args = EngineArgs.mediaServerCheck(kind: kind, url: url)
        let result = await run(args, ctx: ctx, timeout: 45)
        if result.ok {
            if kind.needsSecret && result.tokenOK != true {
                connection = .failed(result.message.isEmpty ? String(localized: "\(serverName) was found, but the \(kind.secretLabel.lowercased()) is missing.") : result.message)
            } else {
                let libs = result.sections.map(\.title).filter { !$0.isEmpty }
                let connected = result.discovered == true ? String(localized: "Connected to \(serverName) on this Mac.")
                    : String(localized: "Connected to \(serverName).")
                connection = .succeeded(connected + (libs.isEmpty ? "" : " " + String(localized: "Libraries: \(libs.joined(separator: ", ")).")))
            }
        } else {
            connection = .failed(result.message)
        }
    }

    /// Asks the server to rescan the library that holds `library` after a fix.
    /// `changedSubpaths` are folders relative to the library (Plex rescans only those;
    /// empty = the whole library). Does nothing when not configured.
    @discardableResult
    func refreshAfterFix(changedSubpaths: [String], library: URL, type: LibraryType) async -> MediaServerResult? {
        guard isConfigured, let ctx = context() else { return nil }
        generation += 1
        let mine = generation
        refresh = .working(String(localized: "Asking \(serverName) to rescan…"))
        trash = .idle
        lastRefreshed = nil
        let args = EngineArgs.mediaServerRefresh(kind: kind, url: url, library: library.path, type: type,
                                                 changedSubpaths: changedSubpaths)
        let result = await run(args, ctx: ctx, timeout: 120)
        // A newer rescan (or a new run) has started since: this answer is out of date.
        guard mine == generation else { return result }
        if result.ok {
            refresh = .succeeded(result.message)
            lastRefreshed = (library, type)
        } else {
            refresh = .failed(result.message)
            lastRefreshed = nil
        }
        return result
    }

    /// "Empty Trash in Plex": rescans the last library again, waits for the scan
    /// and only then empties its trash (the engine leaves it alone on a timeout).
    @discardableResult
    func emptyTrash() async -> MediaServerResult? {
        guard canEmptyTrash, let last = lastRefreshed, let ctx = context() else { return nil }
        let mine = generation
        trash = .working(String(localized: "Waiting for Plex to finish scanning, then emptying the trash…"))
        let args = EngineArgs.mediaServerRefresh(kind: kind, url: url, library: last.library.path,
                                                 type: last.type, emptyTrash: true)
        let result = await run(args, ctx: ctx, timeout: 400)
        guard mine == generation else { return result }
        if result.ok && result.trashEmptied == true {
            trash = .succeeded(result.message)
        } else {
            trash = .failed(result.message)
        }
        return result
    }

    // MARK: - Running the engine

    private struct Context: Sendable {
        var python: URL
        var environment: [String: String]
    }

    private func context() -> Context? {
        guard let paths, let home else { return nil }
        let base = EngineLocator.environment(engineDir: paths.engineDir, home: home)
        let secret = keychain.get(account: kind.rawValue)
        let env = EngineArgs.mediaServerEnvironment(base: base, kind: kind, secret: secret,
                                                    user: kind.hasUser ? kodiUser : nil)
        return Context(python: paths.python, environment: env)
    }

    private func run(_ args: [String], ctx: Context, timeout: TimeInterval) async -> MediaServerResult {
        await Task.detached(priority: .userInitiated) {
            MediaServerRunner.run(python: ctx.python, arguments: args, environment: ctx.environment, timeout: timeout)
        }.value
    }

    /// A new job starts (a fix, an undo, writing info files): forget the last run's rescan
    /// and trash status, and drop any answer still on its way for it.
    func beginRun() {
        resetRefresh()
    }

    private func resetRefresh() {
        generation += 1
        refresh = .idle
        trash = .idle
        lastRefreshed = nil
    }
}

/// A small wrapper around SecItem for generic passwords (one per server kind).
struct Keychain: Sendable {
    let service: String

    private func query(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    func exists(account: String) -> Bool {
        var q = query(account)
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        return SecItemCopyMatching(q as CFDictionary, nil) == errSecSuccess
    }

    func get(account: String) -> String? {
        var q = query(account)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &item) == errSecSuccess, let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    @discardableResult
    func set(_ value: String, account: String) -> Bool {
        let data = Data(value.utf8)
        let update: [String: Any] = [kSecValueData as String: data]
        let status = SecItemUpdate(query(account) as CFDictionary, update as CFDictionary)
        if status == errSecSuccess { return true }
        guard status == errSecItemNotFound else { return false }
        var add = query(account)
        add[kSecValueData as String] = data
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlocked
        add[kSecAttrLabel as String] = "Media Fixer media server"
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }

    @discardableResult
    func delete(account: String) -> Bool {
        let status = SecItemDelete(query(account) as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}
