import XCTest
@testable import PlexFixerKit

final class EventParsingTests: XCTestCase {
    func testParsesEveryContractEvent() {
        XCTAssertEqual(EventParser.parse(line: #"{"event":"phase","phase":"scan","message":"Reading the folders"}"#),
                       .phase(phase: "scan", message: "Reading the folders"))
        XCTAssertEqual(EventParser.parse(line: #"{"event":"progress","phase":"probe","done":120,"total":1200,"message":"Checking video files"}"#),
                       .progress(phase: "probe", done: 120, total: 1200, message: "Checking video files"))
        XCTAssertEqual(EventParser.parse(line: #"{"event":"log","level":"WARNING","message":"careful"}"#),
                       .log(level: "warning", message: "careful"))
        XCTAssertEqual(EventParser.parse(line: #"{"event":"error","command":"scan","exit":2,"message":"The movie folder was not found"}"#),
                       .error(command: "scan", exit: 2, message: "The movie folder was not found"))
        XCTAssertNil(EventParser.parse(line: "   "))
        XCTAssertEqual(EventParser.parse(line: "Media Fixer 0.1.0: scanning"), .text("Media Fixer 0.1.0: scanning"))
        XCTAssertEqual(EventParser.parse(line: #"{"event":"future_thing","x":1}"#), .unknown(name: "future_thing"))
        XCTAssertEqual(EventParser.parse(line: "{not json"), .text("{not json"))
    }

    func testParsesScanDone() throws {
        let line = #"{"event":"done","command":"scan","exit":0,"report_dir":"/abs/r","plan":"/abs/r/plan.json","report":"/abs/r/report.html","summary":{"movies":12,"free_auto_bytes":1000},"new_field":[1,2]}"#
        guard case .done(let d)? = EventParser.parse(line: line) else { return XCTFail("not a done event") }
        XCTAssertEqual(d.command, "scan")
        XCTAssertEqual(d.exit, 0)
        XCTAssertEqual(d.reportDir, "/abs/r")
        XCTAssertEqual(d.plan, "/abs/r/plan.json")
        XCTAssertEqual(d.report, "/abs/r/report.html")
        XCTAssertEqual(d.summary["movies"]?.int, 12)
        XCTAssertFalse(d.preview)
        XCTAssertNotNil(d.raw["new_field"])
    }

    func testParsesApplyPreviewDone() throws {
        let line = #"{"event":"done","command":"apply","exit":0,"report_dir":"/r","preview":true,"preview_items":[{"src":"A/www.YTS.MX.jpg","dst":"A/www.YTS.MX.jpg","reason":"junk","category":"junk","size_bytes":53000},{"src":"B","reason":"dup","category":"duplicate","size_bytes":"7"}]}"#
        guard case .done(let d)? = EventParser.parse(line: line) else { return XCTFail("not a done event") }
        XCTAssertTrue(d.preview)
        XCTAssertEqual(d.previewItems.count, 2)
        XCTAssertEqual(d.previewItems[0].sizeBytes, 53000)
        XCTAssertEqual(d.previewItems[1].sizeBytes, 7)
        XCTAssertNil(d.previewItems[1].dst)
        XCTAssertEqual(d.previewItems.map(\.id), [0, 1])
    }

    func testSplitsLinesAtTheByteLevel() {
        var buffer = Data("{\"event\":\"log\",\"message\":\"Pokémon\"}\r\n{\"event\":\"pha".utf8)
        let lines = EventParser.takeLines(from: &buffer)
        XCTAssertEqual(lines.count, 1)
        XCTAssertEqual(EventParser.parse(data: lines[0]), .log(level: "info", message: "Pokémon"))
        XCTAssertEqual(String(decoding: buffer, as: UTF8.self), "{\"event\":\"pha")
        buffer.append(Data("se\",\"phase\":\"plan\"}\n".utf8))
        let more = EventParser.takeLines(from: &buffer)
        XCTAssertEqual(more.count, 1)
        XCTAssertEqual(EventParser.parse(data: more[0]), .phase(phase: "plan", message: nil))
        XCTAssertTrue(buffer.isEmpty)
    }

    func testHistoryDecoding() {
        let json = #"[{"run_dir":"/H/2026-01-01_10-00-00 cleanup","kind":"cleanup","created_at":"2026-01-01T10:00:00","items":3,"bytes":1000000,"undone":false,"journal":"/H/x.jsonl"},{"run_dir":"/H/2026-01-01_09-00-00 tidy","kind":"tidy","created_at":"2026-01-01T09:00:00","items":120,"bytes":0,"undone":true},"junk"]"#
        let runs = HistoryRun.decodeList(Data(json.utf8))
        XCTAssertEqual(runs?.count, 2)
        XCTAssertEqual(runs?.first?.items, 3)
        XCTAssertEqual(runs?.last?.undone, true)
        XCTAssertEqual(runs?.last?.kindTitle, "Rename & organize")
        XCTAssertNotNil(runs?.first?.date)
        XCTAssertEqual(HistoryRun.decodeList(Data("[]".utf8))?.count, 0)
    }
}

final class ArgumentTests: XCTestCase {
    func testDefaultMovieScanAddsOnlyTheContractFlags() {
        let a = EngineArgs.movieScan(library: "/M", out: "/H/reports/x", options: ScanOptions(), ffprobe: "/opt/homebrew/bin/ffprobe")
        XCTAssertEqual(a, ["-B", "-m", "plexfixer", "scan", "/M", "--json-progress", "--no-open",
                           "--out", "/H/reports/x", "--ffprobe", "/opt/homebrew/bin/ffprobe", "--min-quality", "720"])
        XCTAssertEqual(ScanOptions().minQuality, 720)
    }

    func testSectionActions() {
        XCTAssertEqual(EngineArgs.apply(report: "/R", yes: true, excludeFile: nil, only: ["duplicate"]),
                       ["-B", "-m", "plexfixer", "apply", "/R", "--yes", "--only", "duplicate", "--json-progress"])
        XCTAssertEqual(EngineArgs.artworkFetch(report: "/R"),
                       ["-B", "-m", "plexfixer.artwork", "fetch", "/R", "--yes", "--json-progress"])
        XCTAssertEqual(EngineArgs.artworkUndo(runDir: "/H/x artwork"),
                       ["-B", "-m", "plexfixer.artwork", "undo", "/H/x artwork", "--yes", "--json-progress"])
    }

    func testEveryMovieSettingBecomesAFlag() {
        var o = ScanOptions()
        o.keepPolicy = .smallest
        o.fourK = .fourKOnly
        o.minQuality = 720
        o.qualityTags = false
        o.idTag = .imdb
        o.collectionMin = 3
        o.online = true
        o.onlineSource = .free
        o.workers = 4
        let a = EngineArgs.movieScan(library: "/M", out: nil, options: o, ffprobe: "/f")
        XCTAssertEqual(a, ["-B", "-m", "plexfixer", "scan", "/M", "--json-progress", "--no-open",
                           "--ffprobe", "/f", "--workers", "4", "--keep", "smallest", "--4k-only",
                           "--min-quality", "720", "--no-quality-tags", "--id-tag", "imdb",
                           "--collection-min", "3", "--online", "--online-source", "free"])
        o.fourK = .keepBoth
        o.useCollections = false
        o.useProbe = false
        o.onlineSource = .auto
        let b = EngineArgs.movieScan(library: "/M", out: nil, options: o, ffprobe: "/f")
        XCTAssertTrue(b.contains("--keep-1080p-with-4k"))
        XCTAssertFalse(b.contains("--4k-only"))
        XCTAssertTrue(b.contains("--no-collections"))
        XCTAssertFalse(b.contains("--collection-min"))
        XCTAssertTrue(b.contains("--no-probe"))
        XCTAssertFalse(b.contains("--ffprobe"))
        XCTAssertFalse(b.contains("--online-source"))
    }

    func testScanWithoutCheckingFiles() {
        let a = EngineArgs.movieScan(library: "/M", out: nil, options: ScanOptions(), ffprobe: "/f", noProbe: true)
        XCTAssertTrue(a.contains("--no-probe"))
        XCTAssertFalse(a.contains("--ffprobe"))
        let b = EngineArgs.movieScan(library: "/M", out: nil, options: ScanOptions(), ffprobe: nil)
        XCTAssertTrue(b.contains("--no-probe"))
    }

    func testTVScanUsesOnlyTVFlags() {
        var o = ScanOptions()
        o.keepPolicy = .lowest
        o.fourK = .fourKOnly
        o.minQuality = 720
        o.workers = 2
        o.idTag = .imdb
        o.episodeTitles = false
        o.qualityTags = false
        o.online = true
        o.onlineSource = .free
        o.tvIdTag = "tvdb"
        let a = EngineArgs.tvScan(library: "/TV", out: "/H/r tv", options: o, ffprobe: "/f")
        XCTAssertEqual(a, ["-B", "-m", "plexfixer.tv", "scan", "/TV", "--json-progress", "--out", "/H/r tv",
                           "--ffprobe", "/f", "--workers", "2", "--keep", "lowest", "--min-quality", "720",
                           "--online", "--no-episode-titles", "--no-quality-tags", "--id-tag", "tvdb"])
        for movieOnly in ["--no-open", "--4k-only", "--keep-1080p-with-4k", "--online-source", "--no-collections", "imdb"] {
            XCTAssertFalse(a.contains(movieOnly), movieOnly)
        }
    }

    func testFixCommands() {
        XCTAssertEqual(EngineArgs.apply(report: "/r", yes: true, excludeFile: "/x.json"),
                       ["-B", "-m", "plexfixer", "apply", "/r", "--yes", "--exclude", "/x.json", "--json-progress"])
        XCTAssertEqual(EngineArgs.apply(report: "/r", yes: false, excludeFile: nil),
                       ["-B", "-m", "plexfixer", "apply", "/r", "--json-progress"])
        XCTAssertEqual(EngineArgs.apply(type: .tv, report: "/r tv", yes: true, excludeFile: nil),
                       ["-B", "-m", "plexfixer.tv", "apply", "/r tv", "--yes", "--json-progress"])
        XCTAssertEqual(EngineArgs.tidy(report: "/r", yes: true, leaveAloneFile: "/l.json"),
                       ["-B", "-m", "plexfixer", "tidy", "/r", "--yes", "--leave-alone", "/l.json", "--json-progress"])
        XCTAssertEqual(EngineArgs.undo(runDir: "/H/run", tv: false),
                       ["-B", "-m", "plexfixer", "undo", "/H/run", "--yes", "--json-progress"])
        XCTAssertEqual(EngineArgs.undo(runDir: "/H/run tv", tv: true),
                       ["-B", "-m", "plexfixer.tv", "undo", "/H/run tv", "--yes", "--json-progress"])
        XCTAssertEqual(EngineArgs.history(library: "/M"), ["-B", "-m", "plexfixer", "history", "/M", "--json"])
    }

    func testSettingsRoundTripThroughUserDefaults() throws {
        let suite = "PlexFixerTests-\(UUID().uuidString)"
        let d = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { d.removePersistentDomain(forName: suite) }
        XCTAssertEqual(ScanOptions(defaults: d), ScanOptions(), "nothing saved = engine defaults")
        d.set("lowest", forKey: SettingsKey.keepPolicy)
        d.set("keepBoth", forKey: SettingsKey.fourK)
        d.set(576, forKey: SettingsKey.minQuality)
        d.set(false, forKey: SettingsKey.qualityTags)
        d.set("tmdb", forKey: SettingsKey.idTag)
        d.set(false, forKey: SettingsKey.useCollections)
        d.set(true, forKey: SettingsKey.online)
        d.set("tmdb", forKey: SettingsKey.onlineSource)
        d.set(false, forKey: SettingsKey.useProbe)
        d.set(99, forKey: SettingsKey.workers)
        d.set(123, forKey: SettingsKey.minQuality + "x")
        let o = ScanOptions(defaults: d)
        XCTAssertEqual(o.keepPolicy, .lowest)
        XCTAssertEqual(o.fourK, .keepBoth)
        XCTAssertEqual(o.minQuality, 576)
        XCTAssertFalse(o.qualityTags)
        XCTAssertEqual(o.idTag, .tmdb)
        XCTAssertFalse(o.useCollections)
        XCTAssertTrue(o.online)
        XCTAssertEqual(o.onlineSource, .tmdb)
        XCTAssertFalse(o.useProbe)
        XCTAssertEqual(o.workers, 16, "clamped to 1-16")
        let a = EngineArgs.movieScan(library: "/M", out: nil, options: o, ffprobe: "/f")
        XCTAssertEqual(a, ["-B", "-m", "plexfixer", "scan", "/M", "--json-progress", "--no-open", "--no-probe",
                           "--workers", "16", "--keep", "lowest", "--keep-1080p-with-4k", "--min-quality", "576",
                           "--no-quality-tags", "--id-tag", "tmdb", "--no-collections", "--online",
                           "--online-source", "tmdb"])
    }

    func testSelectionsBecomeExcludeAndLeaveAloneLists() throws {
        var s = Selections()
        XCTAssertTrue(s.isEmpty)
        s.keptCopies = ["Cars/Cars (2006)/Cars (2006).mp4"]
        s.skippedCleanup = ["Old Folder", "A/www.YTS.MX.jpg"]
        s.leaveAlone = ["Life (2009)/Life.mp4"]
        XCTAssertEqual(s.excludeList, ["Cars/Cars (2006)/Cars (2006).mp4", "A/www.YTS.MX.jpg", "Old Folder"])
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pf-sel-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let url = try XCTUnwrap(try Selections.writeList(s.excludeList, named: "exclude", in: dir))
        let back = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String]
        XCTAssertEqual(back, s.excludeList)
        XCTAssertNil(try Selections.writeList([], named: "none", in: dir))
    }

    func testEnvironmentOverlaysContractVariables() {
        let env = EngineLocator.environment(engineDir: URL(fileURLWithPath: "/E"), home: URL(fileURLWithPath: "/H"),
                                            base: ["HOME": "/Users/x", "PATH": "/weird", "PYTHONHOME": "/bad"])
        XCTAssertEqual(env["HOME"], "/Users/x")
        XCTAssertEqual(env["PYTHONPATH"], "/E")
        XCTAssertEqual(env["PLEXFIXER_HOME"], "/H")
        XCTAssertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        XCTAssertEqual(env["PYTHONUNBUFFERED"], "1")
        XCTAssertEqual(env["PATH"], "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")
        XCTAssertNil(env["PYTHONHOME"])
    }

    func testLocalConfigKeepsOtherKeys() throws {
        let home = FileManager.default.temporaryDirectory.appendingPathComponent("pf-home-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: home) }
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        try Data(#"{"four_k":"4k-only","tmdb_api_key":"old"}"#.utf8).write(to: LocalConfig.url(home: home))
        try LocalConfig.update(home: home, ["tmdb_api_key": "new", "fanart_api_key": " f "])
        var obj = LocalConfig.read(home: home)
        XCTAssertEqual(obj["four_k"] as? String, "4k-only")
        XCTAssertEqual(obj["tmdb_api_key"] as? String, "new")
        XCTAssertEqual(obj["fanart_api_key"] as? String, "f")
        try LocalConfig.update(home: home, ["fanart_api_key": ""])
        obj = LocalConfig.read(home: home)
        XCTAssertNil(obj["fanart_api_key"])
        XCTAssertEqual(obj["four_k"] as? String, "4k-only")
    }

    func testShellLineQuotes() {
        XCTAssertEqual(EngineArgs.shellLine(executable: "/usr/bin/python3", arguments: ["-m", "plexfixer", "/Volumes/Media Drive/Movies", "it's"]),
                       "/usr/bin/python3 -m plexfixer '/Volumes/Media Drive/Movies' 'it'\\''s'")
    }

    func testTargetFlagOnlyWhenNotPlex() {
        var o = ScanOptions()
        XCTAssertFalse(EngineArgs.movieScan(library: "/M", out: nil, options: o, ffprobe: nil).contains("--target"))
        XCTAssertFalse(EngineArgs.tvScan(library: "/T", out: nil, options: o, ffprobe: nil).contains("--target"))
        o.target = .jellyfin
        XCTAssertEqual(EngineArgs.movieScan(library: "/M", out: nil, options: o, ffprobe: nil).suffix(2), ["--target", "jellyfin"])
        XCTAssertEqual(EngineArgs.tvScan(library: "/T", out: nil, options: o, ffprobe: nil).suffix(2), ["--target", "jellyfin"])
    }
}
