import XCTest
@testable import PlexFixerKit

/// The rescan helper's command lines: the secret must only ever travel in the
/// environment, never in the arguments or the logged shell line.
final class MediaServerTests: XCTestCase {
    let secret = "Zq8xTokenSecret_123"
    let python = "/usr/bin/python3"

    private func allCommands(url: String?) -> [(MediaServerKind, [String])] {
        MediaServerKind.allCases.flatMap { kind -> [(MediaServerKind, [String])] in
            [(kind, EngineArgs.mediaServerCheck(kind: kind, url: url)),
             (kind, EngineArgs.mediaServerSections(kind: kind, url: url)),
             (kind, EngineArgs.mediaServerRefresh(kind: kind, url: url, library: "/Volumes/Media/Movies", type: .movies,
                                                  changedSubpaths: ["Alien (1979)"], emptyTrash: true))]
        }
    }

    func testNoTokenInArgsOrShellLine() {
        let base = ["PATH": "/usr/bin:/bin"]
        for url in [nil, "", "http://192.168.1.20:32400"] {
            for (kind, args) in allCommands(url: url) {
                let env = EngineArgs.mediaServerEnvironment(base: base, kind: kind, secret: secret, user: "kodi")
                XCTAssertFalse(args.contains { $0.contains(secret) }, "\(kind) args carry the secret")
                XCTAssertFalse(args.contains("--token"), "\(kind) args must not use --token")
                let line = EngineArgs.shellLine(executable: python, arguments: args)
                XCTAssertFalse(line.contains(secret), "\(kind) shell line carries the secret: \(line)")
                XCTAssertTrue(env.values.contains(secret), "\(kind): the secret goes in the environment")
            }
        }
    }

    func testEnvironmentPerKind() {
        let base = ["PATH": "/usr/bin", "PLEXFIXER_PLEX_TOKEN": "stale", "PLEXFIXER_MEDIASERVER_KEY": "stale",
                    "PLEXFIXER_KODI_PASSWORD": "stale", "PLEXFIXER_PLEX_URL": "http://elsewhere"]
        let plex = EngineArgs.mediaServerEnvironment(base: base, kind: .plex, secret: "  \(secret) ")
        XCTAssertEqual(plex["PLEXFIXER_PLEX_TOKEN"], secret)
        XCTAssertNil(plex["PLEXFIXER_MEDIASERVER_KEY"])
        XCTAssertNil(plex["PLEXFIXER_PLEX_URL"], "inherited variables are cleared")
        XCTAssertEqual(plex["PATH"], "/usr/bin")

        for kind in [MediaServerKind.jellyfin, .emby] {
            let env = EngineArgs.mediaServerEnvironment(base: base, kind: kind, secret: secret)
            XCTAssertEqual(env["PLEXFIXER_MEDIASERVER_KEY"], secret)
            XCTAssertNil(env["PLEXFIXER_PLEX_TOKEN"])
        }

        let kodi = EngineArgs.mediaServerEnvironment(base: base, kind: .kodi, secret: " pass word ", user: " kodi ")
        XCTAssertEqual(kodi["PLEXFIXER_KODI_USER"], "kodi")
        XCTAssertEqual(kodi["PLEXFIXER_KODI_PASSWORD"], " pass word ", "Kodi passwords are passed as typed")

        let none = EngineArgs.mediaServerEnvironment(base: base, kind: .plex, secret: nil)
        XCTAssertNil(none["PLEXFIXER_PLEX_TOKEN"], "no secret: nothing inherited either")
    }

    func testCommandLines() {
        XCTAssertEqual(EngineArgs.mediaServerCheck(kind: .plex, url: nil),
                       ["-B", "-m", "plexfixer.plexserver", "check", "--server", "plex", "--json"])
        XCTAssertEqual(EngineArgs.mediaServerSections(kind: .jellyfin, url: " http://10.0.0.5:8096 "),
                       ["-B", "-m", "plexfixer.plexserver", "sections", "--server", "jellyfin",
                        "--url", "http://10.0.0.5:8096", "--json"])
        XCTAssertEqual(EngineArgs.mediaServerRefresh(kind: .plex, url: "10.0.0.5", library: "/L/TV", type: .tv,
                                                     changedSubpaths: ["Bluey (2018)", " ", "Bluey (2018)", "Show 2"],
                                                     emptyTrash: true),
                       ["-B", "-m", "plexfixer.plexserver", "refresh", "/L/TV", "--server", "plex", "--url", "10.0.0.5",
                        "--type", "show", "--path", "Bluey (2018)", "--path", "Show 2", "--empty-trash", "--json"])
        XCTAssertFalse(EngineArgs.mediaServerRefresh(kind: .emby, url: nil, library: "/L", type: .movies,
                                                     emptyTrash: true).contains("--empty-trash"),
                       "only Plex has a library trash")
    }

    func testKindsFollowTheTarget() {
        XCTAssertEqual(MediaServerKind(target: .plex), .plex)
        XCTAssertEqual(MediaServerKind(target: .jellyfin), .jellyfin)
        XCTAssertEqual(MediaServerKind(target: .emby), .emby)
        XCTAssertEqual(MediaServerKind(target: .kodi), .kodi)
        XCTAssertEqual(MediaServerKind(target: .generic), .plex)
        XCTAssertEqual(MediaServerKind.jellyfin.defaultPort, 8096)
        XCTAssertFalse(MediaServerKind.kodi.needsSecret)
        XCTAssertTrue(MediaServerKind.plex.hasTrash)
    }

    func testDecodesResults() throws {
        let check = #"{"ok": true, "command": "check", "url": "http://10.0.0.5:8096", "server_kind": "jellyfin", "server_name": "Jellyfin", "discovered": false, "server": {"version": "10.9.11"}, "token_set": true, "token_ok": true, "sections": [{"key": "f1", "title": "Movies", "type": "movie", "locations": ["/media/Movies"], "agent": ""}], "message": "Jellyfin found; the connection works (1 library)."}"#
        let r = try XCTUnwrap(MediaServerResult.parse(stdout: "noise\n" + check + "\n"))
        XCTAssertTrue(r.ok)
        XCTAssertEqual(r.serverKind, "jellyfin")
        XCTAssertEqual(r.tokenOK, true)
        XCTAssertEqual(r.sections.map(\.title), ["Movies"])

        let refresh = #"{"command": "refresh", "discovered": false, "server_kind": "plex", "server_name": "Plex", "ok": true, "url": "http://h:32400", "server": "http://h:32400", "section": {"key": "1", "title": "Movies", "type": "movie", "locations": ["/M"]}, "scanned": ["(whole library)"], "whole_library": true, "scan_finished": null, "trash_emptied": false, "notes": [], "message": "Plex is rescanning the whole library in \"Movies\"."}"#
        let rr = try XCTUnwrap(MediaServerResult.parse(stdout: refresh))
        XCTAssertEqual(rr.section?.title, "Movies")
        XCTAssertNil(rr.scanFinished)
        XCTAssertEqual(rr.trashEmptied, false)

        let fail = #"{"ok": false, "command": "refresh", "error": "auth", "exit": 5, "server_kind": "plex", "message": "Plex did not accept the token"}"#
        let f = try XCTUnwrap(MediaServerResult.parse(stdout: fail))
        XCTAssertFalse(f.ok)
        XCTAssertTrue(f.isAuthProblem)
        XCTAssertEqual(f.exit, 5)
        XCTAssertNil(MediaServerResult.parse(stdout: "Traceback\nboom"))
    }

    /// The real engine, run the way the app runs it, against a port where nothing
    /// listens: the secret goes in through the environment and never comes out.
    func testRealEngineGetsTheSecretFromTheEnvironment() throws {
        let engineDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        guard FileManager.default.fileExists(atPath: engineDir.appendingPathComponent("plexfixer/plexserver.py").path),
              FileManager.default.isExecutableFile(atPath: python) else {
            throw XCTSkip("engine or python3 not available")
        }
        let home = FileManager.default.temporaryDirectory.appendingPathComponent("pf-mediaserver-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: home) }
        let base = EngineLocator.environment(engineDir: engineDir, home: home)
        for kind in MediaServerKind.allCases {
            let env = EngineArgs.mediaServerEnvironment(base: base, kind: kind, secret: secret, user: "kodi")
            // Port 9 (discard) on localhost: nothing answers, so nothing is ever sent anywhere.
            let args = EngineArgs.mediaServerRefresh(kind: kind, url: "http://127.0.0.1:9", library: "/Volumes/Media/Movies",
                                                     type: .movies)
            let out = QuickRun.run(python, args, environment: env, timeout: 60)
            XCTAssertFalse(out.stdout.contains(secret) || out.stderr.contains(secret), "\(kind) printed the secret")
            let r = try XCTUnwrap(MediaServerResult.parse(stdout: out.stdout), "\(kind): \(out.stdout) \(out.stderr)")
            XCTAssertFalse(r.ok)
            XCTAssertEqual(r.error, "not_found", "\(kind): \(r.message)")
            XCTAssertEqual(r.serverKind, kind.rawValue)
        }
    }
}
