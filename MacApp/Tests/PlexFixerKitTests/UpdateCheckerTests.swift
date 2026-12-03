import CryptoKit
import XCTest
@testable import PlexFixerKit

/// The update check against fixture JSON. No test sends a network request: every request goes to
/// FixtureTransport.
final class UpdateCheckerTests: XCTestCase {

    // A trimmed copy of GitHub's /releases/latest answer.
    static let releaseJSON = """
    {
      "url": "https://api.github.com/repos/BryanPuckettGH/media-fixer/releases/1",
      "html_url": "https://github.com/BryanPuckettGH/media-fixer/releases/tag/v2.1.0",
      "tag_name": "v2.1.0",
      "name": "Media Fixer 2.1.0",
      "draft": false,
      "prerelease": false,
      "published_at": "2026-12-10T12:00:00Z",
      "body": "### New\\n- Smaller download\\n- Update check",
      "assets": [
        {"name": "Media-Fixer.dmg", "size": 80900000, "digest": "sha256:\(String(repeating: "a", count: 64))",
         "browser_download_url": "https://github.com/BryanPuckettGH/media-fixer/releases/download/v2.1.0/Media-Fixer.dmg"},
        {"name": "Media-Fixer-arm64.dmg", "size": 33000000, "digest": "sha256:\(String(repeating: "b", count: 64))",
         "browser_download_url": "https://github.com/BryanPuckettGH/media-fixer/releases/download/v2.1.0/Media-Fixer-arm64.dmg"},
        {"name": "Media-Fixer-x86_64.dmg", "size": 50000000, "digest": null,
         "browser_download_url": "https://github.com/BryanPuckettGH/media-fixer/releases/download/v2.1.0/Media-Fixer-x86_64.dmg"}
      ]
    }
    """

    final class FixtureTransport: UpdateTransport, @unchecked Sendable {
        struct Reply { var status: Int; var body: Data; var headers: [String: String] = [:] }
        private let lock = NSLock()
        private var replies: [Reply]
        private(set) var requests: [URLRequest] = []
        var downloadBody = Data()
        var downloadStatus = 200
        let tmp: URL

        init(_ replies: [Reply], tmp: URL) { self.replies = replies; self.tmp = tmp }

        func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
            let reply: Reply = lock.withLock {
                requests.append(request)
                return replies.isEmpty ? Reply(status: 500, body: Data()) : replies.removeFirst()
            }
            let http = HTTPURLResponse(url: request.url!, statusCode: reply.status, httpVersion: "HTTP/1.1", headerFields: reply.headers)!
            return (reply.body, http)
        }

        func download(for request: URLRequest) async throws -> (URL, HTTPURLResponse) {
            lock.withLock { requests.append(request) }
            let file = tmp.appendingPathComponent("dl-\(UUID().uuidString)")
            try downloadBody.write(to: file)
            return (file, HTTPURLResponse(url: request.url!, statusCode: downloadStatus, httpVersion: "HTTP/1.1", headerFields: [:])!)
        }
    }

    var tmp: URL!
    var defaults: UserDefaults!
    var suiteName: String!
    var clock = Date(timeIntervalSince1970: 1_800_000_000)

    override func setUpWithError() throws {
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pf-update-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        suiteName = "pf-update-tests-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suiteName)
    }

    override func tearDownWithError() throws {
        defaults.removePersistentDomain(forName: suiteName)
        try? FileManager.default.removeItem(at: tmp)
    }

    @MainActor
    func makeChecker(_ transport: FixtureTransport, version: String = "2.0.2", env: [String: String] = [:]) -> UpdateChecker {
        UpdateChecker(currentVersion: version, defaults: defaults, transport: transport, now: { [unowned self] in self.clock }, environment: env)
    }

    func ok(_ json: String = releaseJSON, etag: String? = "W/\"abc\"") -> FixtureTransport.Reply {
        FixtureTransport.Reply(status: 200, body: Data(json.utf8), headers: etag.map { ["ETag": $0] } ?? [:])
    }

    // MARK: Versions

    func testVersionCompare() {
        XCTAssertTrue(AppVersion.isNewer("v2.1.0", than: "2.0.2"))
        XCTAssertTrue(AppVersion.isNewer("2.0.10", than: "2.0.9"), "numeric, not text, comparison")
        XCTAssertTrue(AppVersion.isNewer("3", than: "2.9.9"))
        XCTAssertFalse(AppVersion.isNewer("2.1", than: "2.1.0"))
        XCTAssertFalse(AppVersion.isNewer("v2.0.2", than: "2.0.2"))
        XCTAssertFalse(AppVersion.isNewer("2.0.1", than: "2.0.2"))
        XCTAssertFalse(AppVersion.isNewer("", than: "2.0.2"))
        XCTAssertEqual(AppVersion.components("V2.1.0-beta1"), [2, 1, 0])
        XCTAssertEqual(AppVersion.strip(" v2.1.0 "), "2.1.0")
    }

    func testDecodesGitHubRelease() throws {
        let r = try JSONDecoder().decode(ReleaseInfo.self, from: Data(Self.releaseJSON.utf8))
        XCTAssertEqual(r.version, "2.1.0")
        XCTAssertEqual(r.assets.count, 3)
        XCTAssertEqual(r.assets[1].sha256, String(repeating: "b", count: 64))
        XCTAssertNil(r.assets[2].sha256)
        XCTAssertNil(ReleaseInfo.Asset(name: "x", browserDownloadURL: "https://x", digest: "md5:abc").sha256)
    }

    // MARK: Assets

    func testAssetSelectionPrefersThisChip() throws {
        let r = try JSONDecoder().decode(ReleaseInfo.self, from: Data(Self.releaseJSON.utf8))
        XCTAssertEqual(UpdateChecker.selectAsset(in: r, architecture: "arm64")?.name, "Media-Fixer-arm64.dmg")
        XCTAssertEqual(UpdateChecker.selectAsset(in: r, architecture: "x86_64")?.name, "Media-Fixer-x86_64.dmg")
        var universalOnly = r
        universalOnly.assets = r.assets.filter { $0.name == "Media-Fixer.dmg" }
        XCTAssertEqual(UpdateChecker.selectAsset(in: universalOnly, architecture: "arm64")?.name, "Media-Fixer.dmg")
        universalOnly.assets = []
        XCTAssertNil(UpdateChecker.selectAsset(in: universalOnly, architecture: "arm64"))
        XCTAssertTrue(["arm64", "x86_64"].contains(UpdateChecker.hardwareArchitecture()))
    }

    // MARK: Checking and the ETag

    @MainActor
    func testFindsNewerReleaseAndSendsHeaders() async throws {
        let t = FixtureTransport([ok()], tmp: tmp)
        let c = makeChecker(t)
        let state = await c.check()
        guard case .available(let r) = state else { return XCTFail("expected an update, got \(state)") }
        XCTAssertEqual(r.version, "2.1.0")
        XCTAssertEqual(c.state, state)
        let req = try XCTUnwrap(t.requests.first)
        XCTAssertEqual(req.url, UpdateChecker.latestURL)
        XCTAssertEqual(req.value(forHTTPHeaderField: "User-Agent"), "MediaFixer/2.0.2")
        XCTAssertNil(req.value(forHTTPHeaderField: "If-None-Match"), "no ETag on the first request")
        XCTAssertEqual(defaults.string(forKey: UpdateChecker.etagKey), "W/\"abc\"")
        XCTAssertEqual(c.lastCheck, clock)
    }

    @MainActor
    func testNotModifiedUsesTheStoredRelease() async throws {
        let t = FixtureTransport([ok(), .init(status: 304, body: Data())], tmp: tmp)
        let c = makeChecker(t)
        _ = await c.check()
        let second = await c.check()
        XCTAssertEqual(t.requests.count, 2)
        XCTAssertEqual(t.requests[1].value(forHTTPHeaderField: "If-None-Match"), "W/\"abc\"")
        guard case .available(let r) = second else { return XCTFail("a 304 must still report the update, got \(second)") }
        XCTAssertEqual(r.tagName, "v2.1.0")
    }

    @MainActor
    func testNotModifiedWithoutStoredReleaseFailsAndForgetsTheETag() async {
        defaults.set("W/\"stale\"", forKey: UpdateChecker.etagKey)
        let t = FixtureTransport([.init(status: 304, body: Data())], tmp: tmp)
        let c = makeChecker(t)
        let state = await c.check()
        XCTAssertNil(t.requests.first?.value(forHTTPHeaderField: "If-None-Match"), "no stored release: ask fully")
        if case .failed = state {} else { XCTFail("expected a failure, got \(state)") }
        XCTAssertNil(defaults.string(forKey: UpdateChecker.etagKey))
    }

    @MainActor
    func testUpToDateDraftsAndPrereleases() async {
        let same = Self.releaseJSON.replacingOccurrences(of: "v2.1.0", with: "v2.0.2")
        let draft = Self.releaseJSON.replacingOccurrences(of: "\"draft\": false", with: "\"draft\": true")
        let pre = Self.releaseJSON.replacingOccurrences(of: "\"prerelease\": false", with: "\"prerelease\": true")
        let t = FixtureTransport([ok(same), ok(draft), ok(pre), .init(status: 404, body: Data("{}".utf8))], tmp: tmp)
        let c = makeChecker(t)
        for _ in 0..<4 {
            let state = await c.check()
            XCTAssertEqual(state, .upToDate(current: "2.0.2"))
        }
    }

    @MainActor
    func testRateLimitAndServerErrors() async {
        let t = FixtureTransport([.init(status: 403, body: Data()), .init(status: 502, body: Data()), .init(status: 200, body: Data("not json".utf8))], tmp: tmp)
        let c = makeChecker(t)
        let a = await c.check(), b = await c.check(), d = await c.check()
        XCTAssertEqual(a, .failed(UpdateError.rateLimited.localizedDescription))
        XCTAssertEqual(b, .failed(UpdateError.http(502).localizedDescription))
        if case .failed = d {} else { XCTFail("bad JSON must fail, got \(d)") }
        XCTAssertNotNil(c.lastCheck, "a failed check still counts, so a broken network is not asked again and again")
    }

    // MARK: Once a day

    @MainActor
    func testCheckIfDueIsDailyAndRespectsTheSetting() async throws {
        let t = FixtureTransport([ok(), ok()], tmp: tmp)
        let c = makeChecker(t)
        var shown: [String] = []
        c.presenter = { shown.append($0.version) }
        XCTAssertTrue(c.autoCheckEnabled, "updates.autoCheck defaults to on")
        XCTAssertTrue(c.isDue)
        c.checkIfDue()
        try await waitUntil { !shown.isEmpty }
        XCTAssertEqual(shown, ["2.1.0"])
        XCTAssertFalse(c.isDue)

        clock.addTimeInterval(60 * 60)
        c.checkIfDue()
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(t.requests.count, 1, "not again within a day")

        clock.addTimeInterval(24 * 60 * 60)
        XCTAssertTrue(c.isDue)
        defaults.set(false, forKey: UpdateChecker.autoCheckKey)
        c.checkIfDue()
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(t.requests.count, 1, "automatic checks are off")

        defaults.set(true, forKey: UpdateChecker.autoCheckKey)
        c.skip(try XCTUnwrap({ if case .available(let r) = c.state { return r } else { return nil } }()))
        c.checkIfDue()
        try await waitUntil { t.requests.count == 2 && c.state != .checking }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(shown, ["2.1.0"], "a skipped version is not shown again automatically")
    }

    @MainActor
    func testNoAutomaticCheckUnderTestHooks() async throws {
        for env in [["PLEXFIXER_HOME": "/tmp/x"], ["PLEXFIXER_APP_SNAPSHOT_DIR": "/tmp/s"], ["PLEXFIXER_NO_UPDATE_CHECK": "1"]] {
            let t = FixtureTransport([ok()], tmp: tmp)
            let c = makeChecker(t, env: env)
            XCTAssertTrue(c.automaticChecksSuppressed)
            c.checkIfDue()
            try await Task.sleep(nanoseconds: 50_000_000)
            XCTAssertEqual(t.requests.count, 0, "\(env)")
        }
    }

    @MainActor
    func testPresenterSetLaterStillShowsTheRelease() throws {
        let c = makeChecker(FixtureTransport([], tmp: tmp))
        let r = try JSONDecoder().decode(ReleaseInfo.self, from: Data(Self.releaseJSON.utf8))
        c.present(r)
        var shown: [String] = []
        c.presenter = { shown.append($0.tagName) }
        XCTAssertEqual(shown, ["v2.1.0"])
    }

    // MARK: Download

    @MainActor
    func testDownloadVerifiesTheDigest() async throws {
        let payload = Data("pretend disk image".utf8)
        let hex = SHA256.hash(data: payload).map { String(format: "%02x", $0) }.joined()
        let t = FixtureTransport([], tmp: tmp)
        t.downloadBody = payload
        let c = makeChecker(t)
        let out = tmp.appendingPathComponent("Downloads")
        let good = ReleaseInfo.Asset(name: "Media-Fixer-arm64.dmg", browserDownloadURL: "https://example.invalid/Media-Fixer-arm64.dmg", digest: "sha256:\(hex.uppercased())")
        let first = try await c.download(good, to: out)
        XCTAssertEqual(first.lastPathComponent, "Media-Fixer-arm64.dmg")
        XCTAssertEqual(try Data(contentsOf: first), payload)
        let second = try await c.download(good, to: out)
        XCTAssertEqual(second.lastPathComponent, "Media-Fixer-arm64 2.dmg", "never overwrites an earlier download")

        let bad = ReleaseInfo.Asset(name: "Media-Fixer.dmg", browserDownloadURL: "https://example.invalid/Media-Fixer.dmg", digest: "sha256:\(String(repeating: "0", count: 64))")
        do {
            _ = try await c.download(bad, to: out)
            XCTFail("a mismatching file must be refused")
        } catch let e as UpdateError {
            guard case .digestMismatch = e else { return XCTFail("\(e)") }
        }
        XCTAssertFalse(FileManager.default.fileExists(atPath: out.appendingPathComponent("Media-Fixer.dmg").path))

        let none = ReleaseInfo.Asset(name: "Media-Fixer.dmg", browserDownloadURL: "https://example.invalid/Media-Fixer.dmg", digest: nil)
        do {
            _ = try await c.download(none, to: out)
            XCTFail("an asset without a digest must be refused")
        } catch let e as UpdateError {
            XCTAssertEqual(e, .noDigest("Media-Fixer.dmg"))
        }
        let plain = ReleaseInfo.Asset(name: "x.dmg", browserDownloadURL: "http://example.invalid/x.dmg", digest: "sha256:\(hex)")
        do { _ = try await c.download(plain, to: out); XCTFail("http must be refused") } catch {}
        let leftovers = try FileManager.default.contentsOfDirectory(atPath: tmp.path).filter { $0.hasPrefix("dl-") }
        XCTAssertEqual(leftovers, [], "temporary downloads are removed")
    }

    // MARK: helpers

    @MainActor
    func waitUntil(seconds: Double = 5, _ cond: @escaping @MainActor () -> Bool) async throws {
        let end = Date().addingTimeInterval(seconds)
        while !cond() {
            if Date() > end { XCTFail("timed out"); return }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
    }
}
