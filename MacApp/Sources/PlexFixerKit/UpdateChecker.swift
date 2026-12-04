import CryptoKit
import Foundation
import Observation

// The in-app update check. It asks GitHub's releases API for the latest release (at most once a
// day, with an ETag so an unchanged answer costs nothing), compares its version with the app's,
// and, when asked, downloads the disk image for this Mac's chip to ~/Downloads and verifies its
// SHA-256 against the digest GitHub publishes. It never replaces the app itself.

/// One GitHub release, as /repos/{owner}/{repo}/releases/latest returns it (only the fields used).
public struct ReleaseInfo: Codable, Equatable, Sendable {
    public struct Asset: Codable, Equatable, Sendable {
        public var name: String
        public var browserDownloadURL: String
        public var size: Int?
        /// "sha256:<hex>" (GitHub fills it in for assets uploaded since mid-2025; nil before).
        public var digest: String?

        enum CodingKeys: String, CodingKey {
            case name, size, digest
            case browserDownloadURL = "browser_download_url"
        }

        public init(name: String, browserDownloadURL: String, size: Int? = nil, digest: String? = nil) {
            self.name = name; self.browserDownloadURL = browserDownloadURL; self.size = size; self.digest = digest
        }

        /// The lower-case hex SHA-256 from `digest`, nil when there is none (or it is not sha256).
        public var sha256: String? {
            guard let digest, digest.lowercased().hasPrefix("sha256:") else { return nil }
            let hex = String(digest.dropFirst("sha256:".count)).lowercased()
            return hex.count == 64 && hex.allSatisfy({ $0.isHexDigit }) ? hex : nil
        }
    }

    public var tagName: String
    public var name: String?
    public var body: String?
    public var htmlURL: String?
    public var draft: Bool
    public var prerelease: Bool
    public var publishedAt: String?
    public var assets: [Asset]

    enum CodingKeys: String, CodingKey {
        case name, body, draft, prerelease, assets
        case tagName = "tag_name"
        case htmlURL = "html_url"
        case publishedAt = "published_at"
    }

    public init(tagName: String, name: String? = nil, body: String? = nil, htmlURL: String? = nil,
                draft: Bool = false, prerelease: Bool = false, publishedAt: String? = nil, assets: [Asset] = []) {
        self.tagName = tagName; self.name = name; self.body = body; self.htmlURL = htmlURL
        self.draft = draft; self.prerelease = prerelease; self.publishedAt = publishedAt; self.assets = assets
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        tagName = try c.decode(String.self, forKey: .tagName)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        body = try c.decodeIfPresent(String.self, forKey: .body)
        htmlURL = try c.decodeIfPresent(String.self, forKey: .htmlURL)
        draft = try c.decodeIfPresent(Bool.self, forKey: .draft) ?? false
        prerelease = try c.decodeIfPresent(Bool.self, forKey: .prerelease) ?? false
        publishedAt = try c.decodeIfPresent(String.self, forKey: .publishedAt)
        assets = try c.decodeIfPresent([Asset].self, forKey: .assets) ?? []
    }

    /// "2.1.0" for the tag "v2.1.0".
    public var version: String { AppVersion.strip(tagName) }
}

/// Dotted version numbers ("2.0.2", "v2.1", "2.1.0-beta" -> 2.1.0), compared number by number.
public enum AppVersion {
    public static func strip(_ tag: String) -> String {
        var s = tag.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.first == "v" || s.first == "V" { s.removeFirst() }
        return s
    }

    public static func components(_ version: String) -> [Int] {
        strip(version).split(separator: ".").map { part in Int(part.prefix(while: { $0.isNumber })) ?? 0 }
    }

    /// True when `candidate` is a higher version than `current` ("2.1" == "2.1.0").
    public static func isNewer(_ candidate: String, than current: String) -> Bool {
        let a = components(candidate), b = components(current)
        guard !a.isEmpty else { return false }
        for i in 0..<max(a.count, b.count) {
            let x = i < a.count ? a[i] : 0, y = i < b.count ? b[i] : 0
            if x != y { return x > y }
        }
        return false
    }
}

/// How the checker talks to the network (replaced by a fixture transport in tests).
public protocol UpdateTransport: Sendable {
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse)
    /// Downloads to a temporary file the caller then moves.
    func download(for request: URLRequest) async throws -> (URL, HTTPURLResponse)
}

public struct URLSessionUpdateTransport: UpdateTransport {
    public init() {}

    private static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 1800
        config.requestCachePolicy = .reloadIgnoringLocalCacheData   // the ETag is handled here
        return URLSession(configuration: config)
    }()

    public func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await Self.session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw UpdateError.badResponse }
        return (data, http)
    }

    public func download(for request: URLRequest) async throws -> (URL, HTTPURLResponse) {
        let (url, response) = try await Self.session.download(for: request)
        guard let http = response as? HTTPURLResponse else { throw UpdateError.badResponse }
        // The system deletes its temporary file when this returns: keep a copy of our own.
        let keep = FileManager.default.temporaryDirectory.appendingPathComponent("MediaFixer-update-\(UUID().uuidString)")
        try FileManager.default.moveItem(at: url, to: keep)
        return (keep, http)
    }
}

public enum UpdateError: Error, LocalizedError, Equatable {
    case badResponse
    case http(Int)
    case rateLimited
    case noMatchingAsset
    case noDigest(String)
    case digestMismatch(expected: String, actual: String)

    public var errorDescription: String? {
        switch self {
        case .badResponse: return String(localized: "GitHub sent an answer Media Fixer did not understand.")
        case .http(let code): return String(localized: "GitHub answered with error \(String(code)).")
        case .rateLimited: return String(localized: "GitHub is limiting how often it can be asked. Try again in an hour.")
        case .noMatchingAsset: return String(localized: "This release has no disk image for this Mac.")
        case .noDigest(let name): return String(localized: "GitHub did not publish a checksum for \(name), so it could not be verified. Download it from the release page instead.")
        case .digestMismatch: return String(localized: "The downloaded file did not match GitHub's checksum and was deleted. Try again, or download it from the release page.")
        }
    }
}

public enum UpdateState: Equatable, Sendable {
    case idle
    case checking
    case upToDate(current: String)
    case available(ReleaseInfo)
    case failed(String)
}

@MainActor
@Observable
public final class UpdateChecker {
    public static let shared = UpdateChecker()

    // UserDefaults keys. `autoCheckKey` is the Settings contract: @AppStorage("updates.autoCheck"), default true.
    public static let autoCheckKey = "updates.autoCheck"
    public static let lastCheckKey = "updates.lastCheck"
    public static let etagKey = "updates.etag"
    public static let cachedReleaseKey = "updates.cachedRelease"
    public static let skippedVersionKey = "updates.skippedVersion"

    public static let latestURL = URL(string: "https://api.github.com/repos/BryanPuckettGH/media-fixer/releases/latest")!
    public static let releasesPage = URL(string: "https://github.com/BryanPuckettGH/media-fixer/releases/latest")!
    public static let checkInterval: TimeInterval = 24 * 60 * 60

    public private(set) var state: UpdateState = .idle
    /// Set by the UI layer (UpdateUI.swift): shows the "Update available" window. A release found
    /// before it is set is shown as soon as it is.
    @ObservationIgnored public var presenter: ((ReleaseInfo) -> Void)? {
        didSet { if let presenter, let pending = pendingPresentation { pendingPresentation = nil; presenter(pending) } }
    }
    @ObservationIgnored private var pendingPresentation: ReleaseInfo?

    public let currentVersion: String
    let defaults: UserDefaults
    let transport: UpdateTransport
    let now: () -> Date
    let environment: [String: String]
    @ObservationIgnored private var running: Task<UpdateState, Never>?

    public init(currentVersion: String? = nil,
                defaults: UserDefaults = .standard,
                transport: UpdateTransport = URLSessionUpdateTransport(),
                now: @escaping () -> Date = Date.init,
                environment: [String: String] = ProcessInfo.processInfo.environment) {
        self.currentVersion = currentVersion
            ?? (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)
            ?? "0"
        self.defaults = defaults
        self.transport = transport
        self.now = now
        self.environment = environment
    }

    // MARK: Settings

    public var autoCheckEnabled: Bool {
        defaults.object(forKey: Self.autoCheckKey) == nil ? true : defaults.bool(forKey: Self.autoCheckKey)
    }

    public var lastCheck: Date? { defaults.object(forKey: Self.lastCheckKey) as? Date }

    /// The app is running under a test hook (snapshot runs, a test data folder): no automatic checks.
    public var automaticChecksSuppressed: Bool {
        if environment["PLEXFIXER_NO_UPDATE_CHECK"] == "1" { return true }
        for key in ["PLEXFIXER_HOME", "PLEXFIXER_APP_SNAPSHOT_DIR", "PLEXFIXER_APP_SHOW", "PLEXFIXER_APP_SCAN",
                    "PLEXFIXER_APP_OPEN_REPORT", "XCTestConfigurationFilePath"] where !(environment[key] ?? "").isEmpty {
            return true
        }
        return false
    }

    public var isDue: Bool {
        guard let last = lastCheck else { return true }
        let elapsed = now().timeIntervalSince(last)
        return elapsed >= Self.checkInterval || elapsed < 0   // a clock set backwards counts as due
    }

    /// The launch check: does nothing unless automatic checks are on, a day has passed since the last
    /// check, and no test hook is active. A newer version (not skipped) is handed to `presenter`.
    public func checkIfDue() {
        guard autoCheckEnabled, isDue, !automaticChecksSuppressed, running == nil else { return }
        Task { @MainActor in
            let result = await self.check()
            if case .available(let release) = result, self.defaults.string(forKey: Self.skippedVersionKey) != release.version {
                self.present(release)
            }
        }
    }

    public func present(_ release: ReleaseInfo) {
        if let presenter { presenter(release) } else { pendingPresentation = release }
    }

    public func skip(_ release: ReleaseInfo) {
        defaults.set(release.version, forKey: Self.skippedVersionKey)
    }

    // MARK: Checking

    /// Asks GitHub now (also used by "Check for Updates…"). Joins a check that is already running.
    @discardableResult
    public func check() async -> UpdateState {
        if let running { return await running.value }
        state = .checking
        let task = Task { @MainActor () -> UpdateState in
            let result: UpdateState
            do {
                let release = try await self.fetchLatest()
                result = self.evaluate(release)
            } catch {
                result = .failed(error.localizedDescription)
            }
            self.defaults.set(self.now(), forKey: Self.lastCheckKey)
            return result
        }
        running = task
        let result = await task.value
        running = nil
        state = result
        return result
    }

    /// Up to date, or the newer release. Drafts and pre-releases never count as updates.
    public func evaluate(_ release: ReleaseInfo?) -> UpdateState {
        guard let release, !release.draft, !release.prerelease,
              AppVersion.isNewer(release.version, than: currentVersion) else {
            return .upToDate(current: currentVersion)
        }
        return .available(release)
    }

    func request() -> URLRequest {
        var req = URLRequest(url: Self.latestURL)
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        req.setValue("2022-11-28", forHTTPHeaderField: "X-GitHub-Api-Version")
        req.setValue("MediaFixer/\(currentVersion)", forHTTPHeaderField: "User-Agent")
        if let etag = defaults.string(forKey: Self.etagKey), cachedRelease() != nil {
            req.setValue(etag, forHTTPHeaderField: "If-None-Match")
        }
        return req
    }

    func cachedRelease() -> ReleaseInfo? {
        guard let data = defaults.data(forKey: Self.cachedReleaseKey) else { return nil }
        return try? JSONDecoder().decode(ReleaseInfo.self, from: data)
    }

    /// The latest release: fresh on 200 (stored with its ETag), the stored copy on 304. nil when the
    /// repository has no published release yet (404).
    func fetchLatest() async throws -> ReleaseInfo? {
        let (data, http) = try await transport.data(for: request())
        switch http.statusCode {
        case 200:
            let release = try JSONDecoder().decode(ReleaseInfo.self, from: data)
            defaults.set(try JSONEncoder().encode(release), forKey: Self.cachedReleaseKey)
            if let etag = http.value(forHTTPHeaderField: "ETag"), !etag.isEmpty {
                defaults.set(etag, forKey: Self.etagKey)
            } else {
                defaults.removeObject(forKey: Self.etagKey)
            }
            return release
        case 304:
            if let cached = cachedRelease() { return cached }
            defaults.removeObject(forKey: Self.etagKey)   // nothing to fall back on: ask fully next time
            throw UpdateError.badResponse
        case 404:
            return nil
        case 403, 429:
            throw UpdateError.rateLimited
        default:
            throw UpdateError.http(http.statusCode)
        }
    }

    // MARK: Downloading

    /// "arm64" on Apple silicon (also when this process runs under Rosetta), else "x86_64".
    public nonisolated static func hardwareArchitecture() -> String {
        var value: Int32 = 0
        var size = MemoryLayout<Int32>.size
        if sysctlbyname("hw.optional.arm64", &value, &size, nil, 0) == 0, value == 1 { return "arm64" }
        return "x86_64"
    }

    /// Media-Fixer-<arch>.dmg when the release has one, else the universal Media-Fixer.dmg.
    public nonisolated static func selectAsset(in release: ReleaseInfo, architecture: String = hardwareArchitecture()) -> ReleaseInfo.Asset? {
        let names = ["Media-Fixer-\(architecture).dmg", "Media-Fixer.dmg"]
        for name in names {
            if let asset = release.assets.first(where: { $0.name.caseInsensitiveCompare(name) == .orderedSame }) { return asset }
        }
        return nil
    }

    /// Downloads the asset into `folder` (default ~/Downloads) after verifying its SHA-256 against
    /// GitHub's digest. Returns the saved file; a file that does not match is deleted.
    public func download(_ asset: ReleaseInfo.Asset, to folder: URL? = nil) async throws -> URL {
        guard let expected = asset.sha256 else { throw UpdateError.noDigest(asset.name) }
        guard let url = URL(string: asset.browserDownloadURL), url.scheme == "https" else { throw UpdateError.badResponse }
        var req = URLRequest(url: url)
        req.setValue("MediaFixer/\(currentVersion)", forHTTPHeaderField: "User-Agent")
        let (temp, http) = try await transport.download(for: req)
        defer { try? FileManager.default.removeItem(at: temp) }
        guard http.statusCode == 200 else { throw UpdateError.http(http.statusCode) }
        let actual = try Self.sha256(of: temp)
        guard actual == expected else { throw UpdateError.digestMismatch(expected: expected, actual: actual) }
        let dir = folder ?? FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Downloads")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let dest = Self.freeName(for: asset.name, in: dir)
        try FileManager.default.moveItem(at: temp, to: dest)
        return dest
    }

    /// "Media-Fixer.dmg", else "Media-Fixer 2.dmg", "Media-Fixer 3.dmg", ... (never overwrites).
    nonisolated static func freeName(for name: String, in dir: URL) -> URL {
        let base = (name as NSString).deletingPathExtension, ext = (name as NSString).pathExtension
        var candidate = dir.appendingPathComponent(name)
        var n = 2
        while FileManager.default.fileExists(atPath: candidate.path) {
            candidate = dir.appendingPathComponent(ext.isEmpty ? "\(base) \(n)" : "\(base) \(n).\(ext)")
            n += 1
        }
        return candidate
    }

    public nonisolated static func sha256(of file: URL) throws -> String {
        let handle = try FileHandle(forReadingFrom: file)
        defer { try? handle.close() }
        var hasher = SHA256()
        while let chunk = try handle.read(upToCount: 1 << 20), !chunk.isEmpty { hasher.update(data: chunk) }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }
}
