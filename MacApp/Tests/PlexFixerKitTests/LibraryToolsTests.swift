import XCTest
@testable import PlexFixerKit

/// Library Stats (insights.json), the damage check (health.json) and the TV split
/// (split-plan.json). The samples were made by the engine on a test-rig library
/// (MacApp/TestRig/make_messy_library.sh with MIXED=1) and trimmed; paths were shortened.
final class LibraryToolsTests: XCTestCase {

    // MARK: - samples (engine output, trimmed)

    static let insightsSample = #"{"kind":"insights","version":1,"root":"/tmp/Lib/Movies","probed":true,"totals":{"movies":32,"copies":36,"video_files":37,"video_bytes":3416591046,"files":106,"bytes":3421932800,"runtime_hours":71.2,"runtime_known_movies":32,"checked_copies":35,"unchecked_copies":1,"quality_from_names":1,"hdr_copies":5,"collections":4,"missing_art_movies":32,"upgrade_candidates":7,"upgrade_candidates_sd":3,"space_hogs":1,"space_hogs_extra_bytes":25231934910,"duplicate_bytes":314567294},"highlights":["You have 32 movies (36 copies) using 3.4 GB.","61% of your library is 1080p.","14% is 4K (5 files), and 5 files have HDR."],"codecs":[{"key":"hevc","label":"HEVC (H.265)","count":5,"bytes":750683124,"percent":13.9,"bytes_percent":22.0},{"key":"h264","label":"H.264","count":29,"bytes":2547399358,"percent":80.6,"bytes_percent":74.6},{"key":"av1","label":"AV1","count":0,"bytes":0,"percent":0.0,"bytes_percent":0.0}],"audio":[{"key":"1.0","label":"Mono (1.0)","count":0,"bytes":0,"percent":0.0,"bytes_percent":0.0},{"key":"2.0","label":"Stereo (2.0)","count":26,"bytes":2257057754,"percent":72.2,"bytes_percent":66.1},{"key":"5.1","label":"5.1 surround","count":8,"bytes":1041024728,"percent":22.2,"bytes_percent":30.5}],"decades":[{"key":"1960s","label":"1960s","count":1,"bytes":54646005,"percent":3.1,"bytes_percent":1.6,"decade":1960},{"key":"1970s","label":"1970s","count":3,"bytes":287577838,"percent":9.4,"bytes_percent":8.4,"decade":1970},{"key":"1980s","label":"1980s","count":1,"bytes":85670872,"percent":3.1,"bytes_percent":2.5,"decade":1980}],"biggest":[{"unit_id":"Inception (2010) [2160p] [4K] [BluRay] [5.1] [YTS.MX]/Inception.2010.2160p.4K.BluRay.x265.10bit.AAC5.1-[YTS.MX].mkv","title":"Inception","year":2010,"quality":"4K HDR","size_bytes":167786465,"runtime_min":148,"bitrate_mbps":0.15,"folder":"Inception (2010) [2160p] [4K] [BluRay] [5.1] [YTS.MX]"},{"unit_id":"Top Gun - Maverick - IMAX (2022) 2160p/Top.Gun.Maverick.2022.IMAX.2160p.WEB-DL.x265.10bit.HDR.DDP5.1.mkv","title":"Top Gun: Maverick","year":2022,"quality":"4K HDR","size_bytes":164963944,"runtime_min":131,"bitrate_mbps":0.17,"folder":"Top Gun - Maverick - IMAX (2022) 2160p"}],"upgrade_candidates":[{"unit_id":"Kung Fu Panda (2008) 720p/Kung Fu Panda (2008) 720p.mkv","title":"Kung Fu Panda","year":2008,"quality":"720p","width":1280,"height":544,"size_bytes":72159518,"copies":1,"reason":"Only a 720p copy"}],"space_hogs":[{"unit_id":"Interstellar (2014)/Interstellar (2014).mkv","title":"Interstellar","year":2014,"quality":"1080p","size_bytes":146323043,"runtime_min":169,"bitrate_mbps":20.0,"folder":"Interstellar (2014)","typical_mbps":0.09,"ratio":214.7,"extra_bytes":25231934910}],"bitrate_by_quality":[{"key":"4k_hdr","label":"4K HDR","samples":5,"source":"library","typical_mbps":0.15,"threshold_mbps":0.3},{"key":"4k","label":"4K","samples":0,"source":"reference","typical_mbps":14.0,"threshold_mbps":28.0}]}"#

    static let healthSample = #"{"kind":"health","version":1,"created_at":"2026-12-03T18:01:53","source":"/tmp/home/r1","root":"/tmp/Lib/Movies","ffmpeg":"/opt/homebrew/bin/ffmpeg","ffprobe":"/opt/homebrew/bin/ffprobe","settings":{"window_s":20.0,"timeout_s":120.0,"workers":2,"limit":null},"complete":true,"cancelled":false,"videos":[{"relpath":"The Godfather Part II (1974)/The.Godfather.Part.II.1974.DVDRip.XviD.CD1.avi","ok":true,"status":"ok","problems":[],"notes":[],"checked_windows":3,"seconds":0.4,"size_bytes":58729278,"duration_s":6090.0,"played_to_s":6090.0,"decode_errors":0,"windows":[{"name":"start","start_s":0.0,"length_s":20.0,"expected_s":20.0,"decoded_s":20.0,"frames":2,"errors":0,"raw_errors":0,"exit_code":0,"timed_out":false,"interrupted":false,"could_not_run":null,"messages":[],"seconds":0.03}]},{"relpath":"Avatar (2009) [1080p]/Avatar.2009.1080p.BluRay.x264.mkv","ok":false,"status":"damaged","problems":["Can't be opened as a video: the file is damaged or isn't really a video."],"notes":[],"checked_windows":0,"seconds":0.1,"size_bytes":3146962,"duration_s":null,"played_to_s":null,"decode_errors":0,"windows":[]},{"relpath":"Inception (2010) [2160p] [4K] [BluRay] [5.1] [YTS.MX]/Inception.2010.2160p.4K.BluRay.x265.10bit.AAC5.1-[YTS.MX].mkv","ok":false,"status":"damaged","problems":["Ends early: it should run 2:28:00, but it stops at about 0:01 (probably an incomplete download)."],"notes":[],"checked_windows":3,"seconds":1.7,"size_bytes":167786465,"duration_s":8880.021,"played_to_s":1.024,"decode_errors":0,"windows":[{"name":"start","start_s":0.0,"length_s":20.0,"expected_s":20.0,"decoded_s":1.024,"frames":2,"errors":0,"raw_errors":0,"exit_code":0,"timed_out":false,"interrupted":false,"could_not_run":null,"messages":[],"seconds":0.51}]}],"skipped":[],"summary":{"total":37,"checked":37,"ok":2,"damaged":35,"unchecked":0,"skipped":0,"decode_errors":0,"seconds":15.0}}"#

    static let splitPlanSample = #"{"kind":"split-plan","version":1,"root":"/tmp/Lib/Movies","tv_dest":"/tmp/Lib/TV Shows","tv_dest_exists":true,"created_at":"2026-12-03T18:05:15","holding_dir":"/tmp/Lib/_Plex Fixer Holding","same_volume":true,"items":[{"id":"Ted Lasso Season 1 1080p","unit_id":"Ted Lasso Season 1 1080p","src":"/tmp/Lib/Movies/Ted Lasso Season 1 1080p","dst":"/tmp/Lib/TV Shows/Ted Lasso/Ted Lasso Season 1 1080p","src_rel":"Ted Lasso Season 1 1080p","dst_rel":"Ted Lasso/Ted Lasso Season 1 1080p","kind":"season-folder","show":"Ted Lasso","seasons":[1],"episodes":2,"reason":"a TV season folder (season 1): 2 episode files (e.g. Ted.Lasso.S01E01.Pilot.1080p.ATVP.WEB-DL.mkv)","size_bytes":188555838,"status":"auto","is_dir":true,"moves":[{"src":"/tmp/Lib/Movies/Ted Lasso Season 1 1080p","dst":"/tmp/Lib/TV Shows/Ted Lasso/Ted Lasso Season 1 1080p","src_rel":"Ted Lasso Season 1 1080p","dst_rel":"Ted Lasso/Ted Lasso Season 1 1080p","is_dir":true,"size":188555838,"mtime":null,"listing":[["Ted.Lasso.S01E01.Pilot.1080p.ATVP.WEB-DL.mkv",89439328,1796339112.953],["Ted.Lasso.S01E02.Biscuits.1080p.ATVP.WEB-DL.mkv",99116510,1796339112.984]]}]},{"id":"Cosmos.1x03.Sisters.of.the.Sun.mkv","unit_id":"Cosmos.1x03.Sisters.of.the.Sun.mkv","src":"/tmp/Lib/Movies/Cosmos.1x03.Sisters.of.the.Sun.mkv","dst":"/tmp/Lib/TV Shows/Cosmos/Cosmos.1x03.Sisters.of.the.Sun.mkv","src_rel":"Cosmos.1x03.Sisters.of.the.Sun.mkv","dst_rel":"Cosmos/Cosmos.1x03.Sisters.of.the.Sun.mkv","kind":"episode","show":"Cosmos","seasons":[1],"episodes":1,"reason":"a TV episode (1x03); only one episode like it was found, so please check it","size_bytes":68900601,"status":"review","is_dir":false,"moves":[{"src":"/tmp/Lib/Movies/Cosmos.1x03.Sisters.of.the.Sun.mkv","dst":"/tmp/Lib/TV Shows/Cosmos/Cosmos.1x03.Sisters.of.the.Sun.mkv","src_rel":"Cosmos.1x03.Sisters.of.the.Sun.mkv","dst_rel":"Cosmos/Cosmos.1x03.Sisters.of.the.Sun.mkv","is_dir":false,"size":68900601,"mtime":1796339113.042}]},{"id":"The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","unit_id":"The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","src":"/tmp/Lib/Movies/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","dst":"/tmp/Lib/TV Shows/The Bear/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","src_rel":"The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","dst_rel":"The Bear/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","kind":"episode","show":"The Bear","seasons":[1],"episodes":1,"reason":"a TV episode (S01E02); with 1 side file (.srt)","size_bytes":88284004,"status":"auto","is_dir":false,"moves":[{"src":"/tmp/Lib/Movies/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","dst":"/tmp/Lib/TV Shows/The Bear/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","src_rel":"The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","dst_rel":"The Bear/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.mkv","is_dir":false,"size":88283794,"mtime":1796339113.014},{"src":"/tmp/Lib/Movies/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.en.srt","dst":"/tmp/Lib/TV Shows/The Bear/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.en.srt","src_rel":"The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.en.srt","dst_rel":"The Bear/The.Bear.S01E02.Hands.1080p.HULU.WEB-DL.en.srt","is_dir":false,"size":210,"mtime":1796339113.015}]}],"left_alone":[],"summary":{"items":4,"auto":3,"review":1,"shows":4,"episodes":7,"bytes":557839704,"auto_bytes":488939103,"folders_looked_at":36,"loose_files_looked_at":9,"movies_left_alone":37}}"#

    // MARK: - decoding

    func testDecodesInsights() throws {
        let ins = try LibraryInsights.decode(Data(Self.insightsSample.utf8))
        XCTAssertEqual(ins.kind, "insights")
        XCTAssertTrue(ins.probed)
        XCTAssertEqual(ins.totals.movies, 32)
        XCTAssertEqual(ins.totals.copies, 36)
        XCTAssertEqual(ins.totals.spaceHogs, 1)
        XCTAssertEqual(ins.highlights.count, 3)
        XCTAssertTrue(ins.highlights[0].hasPrefix("You have 32 movies"))
        XCTAssertEqual(ins.codecs.map(\.key), ["hevc", "h264", "av1"])
        XCTAssertEqual(ins.codecs.first?.label, "HEVC (H.265)")
        XCTAssertEqual(LibraryInsights.nonEmpty(ins.codecs).count, 2, "AV1 has no files and is not drawn")
        XCTAssertEqual(ins.audio.first?.key, "1.0")
        XCTAssertEqual(ins.decades.first?.decade, 1960)
        XCTAssertEqual(ins.biggest.count, 2)
        let big = try XCTUnwrap(ins.biggest.first)
        XCTAssertEqual(big.title, "Inception")
        XCTAssertEqual(big.year, 2010)
        XCTAssertEqual(big.quality, "4K HDR")
        XCTAssertEqual(big.sizeBytes, 167_786_465)
        XCTAssertEqual(big.displayTitle, "Inception (2010)")
        let hog = try XCTUnwrap(ins.spaceHogs.first)
        XCTAssertEqual(hog.copy.unitId, "Interstellar (2014)/Interstellar (2014).mkv")
        XCTAssertEqual(hog.copy.bitrateMbps, 20.0)
        XCTAssertGreaterThan(hog.extraBytes, 1_000_000_000)
        XCTAssertNotNil(hog.ratio)
        XCTAssertEqual(ins.upgradeCandidates.first?.quality, "720p")
        XCTAssertEqual(ins.bitrateByQuality.first?.source, "library")
    }

    func testDecodesHealth() throws {
        let h = try HealthReport.decode(Data(Self.healthSample.utf8))
        XCTAssertTrue(h.complete)
        XCTAssertFalse(h.cancelled)
        XCTAssertEqual(h.root, "/tmp/Lib/Movies")
        XCTAssertEqual(h.videos.count, 3)
        XCTAssertEqual(h.videos(.ok).count, 1)
        XCTAssertEqual(h.videos(.damaged).count, 2)
        XCTAssertEqual(h.videos(.unchecked).count, 0)
        let avatar = try XCTUnwrap(h.videos.first { $0.relpath.hasPrefix("Avatar") })
        XCTAssertEqual(avatar.status, .damaged)
        XCTAssertEqual(avatar.checkedWindows, 0)
        XCTAssertNil(avatar.durationS)
        XCTAssertTrue(avatar.plainProblem.hasPrefix("Can't be opened"))
        let inception = try XCTUnwrap(h.videos.first { $0.relpath.hasPrefix("Inception") })
        XCTAssertTrue(inception.problems.first?.hasPrefix("Ends early") ?? false)
        XCTAssertEqual(inception.playedToS ?? 0, 1.024, accuracy: 0.001)
        let ok = try XCTUnwrap(h.videos(.ok).first)
        XCTAssertTrue(ok.ok)
        XCTAssertEqual(ok.plainProblem, "Plays from start to end.")
        XCTAssertEqual(h.summary.total, 37)
        XCTAssertThrowsError(try HealthReport.decode(Data(#"{"kind":"insights"}"#.utf8)))
    }

    func testDecodesSplitPlanAndSelection() throws {
        let plan = try SplitPlan.decode(Data(Self.splitPlanSample.utf8))
        XCTAssertEqual(plan.root, "/tmp/Lib/Movies")
        XCTAssertEqual(plan.tvDest, "/tmp/Lib/TV Shows")
        XCTAssertTrue(plan.sameVolume)
        XCTAssertEqual(plan.summary.review, 1)
        XCTAssertEqual(plan.items.count, 3)
        let ted = try XCTUnwrap(plan.items.first { $0.id.hasPrefix("Ted") })
        XCTAssertEqual(ted.kind, "season-folder")
        XCTAssertEqual(ted.kindTitle, "Season folder")
        XCTAssertEqual(ted.show, "Ted Lasso")
        XCTAssertEqual(ted.seasons, [1])
        XCTAssertEqual(ted.seasonText, "Season 1")
        XCTAssertTrue(ted.isDir)
        XCTAssertFalse(ted.needsReview)
        let bear = try XCTUnwrap(plan.items.first { $0.id.hasPrefix("The.Bear") })
        XCTAssertEqual(bear.moveCount, 2, "the episode and its subtitle")
        XCTAssertFalse(bear.isDir)
        let cosmos = try XCTUnwrap(plan.items.first { $0.id.hasPrefix("Cosmos") })
        XCTAssertTrue(cosmos.needsReview)

        var sel = SplitSelection()
        XCTAssertEqual(Set(sel.moving(plan).map(\.id)), [ted.id, bear.id], "review items need an explicit include")
        sel.set(cosmos, move: true)
        sel.set(ted, move: false)
        XCTAssertEqual(Set(sel.moving(plan).map(\.id)), [bear.id, cosmos.id])
        XCTAssertEqual(sel.excludeList(plan), [ted.id])
        XCTAssertEqual(sel.includeList(plan), [cosmos.id])
        sel.set(ted, move: true)
        XCTAssertEqual(sel.excludeList(plan), [])
    }

    func testToleratesMissingFields() throws {
        let ins = try LibraryInsights.decode(Data(#"{"kind":"insights","highlights":["x"],"biggest":[{"unit_id":"a/b.mkv"},42]}"#.utf8))
        XCTAssertEqual(ins.biggest.count, 1)
        XCTAssertEqual(ins.biggest[0].title, "b.mkv")
        XCTAssertEqual(ins.totals.movies, 0)
        let plan = try SplitPlan.decode(Data(#"{"kind":"split-plan","items":[{"id":"x"}]}"#.utf8))
        XCTAssertTrue(plan.items[0].needsReview, "an item without a status is never moved by default")
    }

    // MARK: - command lines

    func testToolArguments() {
        XCTAssertEqual(EngineArgs.insights(report: "/r"), ["-B", "-m", "plexfixer.insights", "/r", "--json-progress"])
        XCTAssertEqual(EngineArgs.healthCheck(report: "/r", ffmpeg: "/opt/homebrew/bin/ffmpeg"),
                       ["-B", "-m", "plexfixer.health", "check", "/r", "--json-progress", "--workers", "2",
                        "--ffmpeg", "/opt/homebrew/bin/ffmpeg"])
        XCTAssertEqual(EngineArgs.healthCheck(report: "/r", workers: 0, ffmpeg: nil),
                       ["-B", "-m", "plexfixer.health", "check", "/r", "--json-progress", "--workers", "1"])
        XCTAssertEqual(EngineArgs.splitScan(movies: "/M", tvDest: "/T", out: "/h/reports/s split"),
                       ["-B", "-m", "plexfixer.split", "scan", "/M", "--tv-dest", "/T", "--out", "/h/reports/s split", "--json-progress"])
        XCTAssertEqual(EngineArgs.splitApply(report: "/r", yes: true, excludeFile: "/e.json", includeFile: "/i.json"),
                       ["-B", "-m", "plexfixer.split", "apply", "/r", "--yes", "--exclude", "/e.json", "--include", "/i.json", "--json-progress"])
        XCTAssertEqual(EngineArgs.splitApply(report: "/r", yes: false),
                       ["-B", "-m", "plexfixer.split", "apply", "/r", "--json-progress"])
        XCTAssertEqual(EngineArgs.splitUndo(runDir: "/H/run"), ["-B", "-m", "plexfixer.split", "undo", "/H/run", "--yes", "--json-progress"])
        let home = URL(fileURLWithPath: "/h")
        let date = Date(timeIntervalSince1970: 0)
        let first = EngineArgs.splitReportDir(home: home, date: date, exists: { _ in false })
        XCTAssertTrue(first.lastPathComponent.hasSuffix(" split"))
        XCTAssertEqual(first.deletingLastPathComponent().path, "/h/reports")
        let second = EngineArgs.splitReportDir(home: home, date: date, exists: { $0 == first.path })
        XCTAssertTrue(second.lastPathComponent.hasSuffix("_2 split"))
    }

    func testFindsFFmpeg() {
        let have: Set<String> = ["/usr/local/bin/ffmpeg", "/opt/x/ffmpeg"]
        XCTAssertEqual(FFmpegLocator.find(nearFFprobe: "/opt/x/ffprobe", isExecutable: have.contains), "/opt/x/ffmpeg")
        XCTAssertEqual(FFmpegLocator.find(nearFFprobe: "/bundle/ffprobe", isExecutable: have.contains), "/usr/local/bin/ffmpeg")
        XCTAssertNil(FFmpegLocator.find(nearFFprobe: nil, isExecutable: { _ in false }))
    }

    // MARK: - the real engine (skipped without python3 >= 3.9)

    private var engineDir: URL {
        // .../MacApp/Tests/PlexFixerKitTests/LibraryToolsTests.swift -> the project folder
        URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
    }

    private func engine(_ args: [String], home: URL) throws -> (events: [EngineEvent], exit: EngineExit) {
        guard case .success(let (python, _)) = EngineLocator.findPython(userPath: nil) else {
            throw XCTSkip("no python3 >= 3.9 here")
        }
        guard FileManager.default.fileExists(atPath: engineDir.appendingPathComponent("plexfixer/split.py").path) else {
            throw XCTSkip("the engine is not next to the tests")
        }
        let p = EngineProcess(executable: python, arguments: args,
                              environment: EngineLocator.environment(engineDir: engineDir, home: home),
                              logURL: home.appendingPathComponent("logs/test.log"), workingDirectory: home)
        let r = p.runCollecting(timeout: 60)
        return (r.events, try XCTUnwrap(r.exit))
    }

    /// Relative path + size of everything in `root` (not the holding folder).
    private func listing(_ root: URL) -> [String] {
        let fm = FileManager.default
        let subs = (try? fm.subpathsOfDirectory(atPath: root.path)) ?? []
        return subs.filter { !$0.hasPrefix("_Plex Fixer Holding") }.map { rel -> String in
            var isDir: ObjCBool = false
            let path = root.appendingPathComponent(rel).path
            _ = fm.fileExists(atPath: path, isDirectory: &isDir)
            let size = (try? fm.attributesOfItem(atPath: path))?[.size] as? Int64 ?? -1
            return "\(rel) \(isDir.boolValue ? "dir" : String(size))"
        }.sorted()
    }

    func testSplitScanApplyUndoRestoresTheListing() throws {
        let fm = FileManager.default
        let tmp = fm.temporaryDirectory.appendingPathComponent("pf-split-\(UUID().uuidString)").resolvingSymlinksInPath()
        defer { try? fm.removeItem(at: tmp) }
        let lib = tmp.appendingPathComponent("Lib")
        let movies = lib.appendingPathComponent("Movies")
        let tv = lib.appendingPathComponent("TV Shows")
        let home = tmp.appendingPathComponent("home")
        for d in [movies, tv, home] { try fm.createDirectory(at: d, withIntermediateDirectories: true) }
        var n = 0
        for rel in ["Fargo (2014)/Season 1/Fargo.S01E01.720p.mkv", "Fargo (2014)/Season 1/Fargo.S01E02.720p.mkv",
                    "Fargo (2014)/Season 2/Fargo.S02E01.720p.mkv",
                    "Ted Lasso Season 1 1080p/Ted.Lasso.S01E01.1080p.mkv", "Ted Lasso Season 1 1080p/Ted.Lasso.S01E02.1080p.mkv",
                    "The.Bear.S01E02.1080p.mkv", "The.Bear.S01E02.1080p.en.srt", "Cosmos.1x03.Sisters.of.the.Sun.mkv",
                    "Se7en (1995)/Se7en.1995.1080p.BluRay.mkv", "2001 A Space Odyssey (1968)/2001.A.Space.Odyssey.1968.mkv",
                    "Inception (2010)/Inception (2010).mkv"] {
            n += 1
            let u = movies.appendingPathComponent(rel)
            try fm.createDirectory(at: u.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(repeating: UInt8(n), count: 1000 + n).write(to: u)
        }
        let before = listing(lib)

        // scan
        let out = EngineArgs.splitReportDir(home: home)
        let scan = try engine(EngineArgs.splitScan(movies: movies.path, tvDest: tv.path, out: out.path), home: home)
        XCTAssertTrue(scan.exit.succeeded, scan.exit.errorMessage ?? "")
        let plan = try SplitPlan.load(from: out.appendingPathComponent(SplitPlan.fileName))
        XCTAssertEqual(Set(plan.items.map(\.id)),
                       ["Fargo (2014)", "Ted Lasso Season 1 1080p", "The.Bear.S01E02.1080p.mkv", "Cosmos.1x03.Sisters.of.the.Sun.mkv"],
                       "the decoys (Se7en, 2001) are movies")
        XCTAssertEqual(plan.items.filter(\.needsReview).map(\.id), ["Cosmos.1x03.Sisters.of.the.Sun.mkv"])
        XCTAssertEqual(listing(lib), before, "a scan changes nothing")

        // apply: leave Ted Lasso, include the review item
        var sel = SplitSelection()
        for item in plan.items {
            if item.id.hasPrefix("Ted") { sel.set(item, move: false) }
            if item.needsReview { sel.set(item, move: true) }
        }
        let lists = home.appendingPathComponent("selections")
        let ex = try Selections.writeList(sel.excludeList(plan), named: "split exclude", in: lists)
        let inc = try Selections.writeList(sel.includeList(plan), named: "split include", in: lists)
        let apply = try engine(EngineArgs.splitApply(report: out.path, yes: true, excludeFile: ex?.path, includeFile: inc?.path), home: home)
        XCTAssertTrue(apply.exit.succeeded, apply.exit.errorMessage ?? "")
        let done = try XCTUnwrap(apply.exit.done)
        XCTAssertEqual(done.summary["moved"]?.int, 3)
        let runDir = try XCTUnwrap(done.runDir)
        XCTAssertTrue(fm.fileExists(atPath: tv.appendingPathComponent("Fargo (2014)/Season 2/Fargo.S02E01.720p.mkv").path))
        XCTAssertTrue(fm.fileExists(atPath: tv.appendingPathComponent("The Bear/The.Bear.S01E02.1080p.en.srt").path))
        XCTAssertTrue(fm.fileExists(atPath: tv.appendingPathComponent("Cosmos/Cosmos.1x03.Sisters.of.the.Sun.mkv").path))
        XCTAssertTrue(fm.fileExists(atPath: movies.appendingPathComponent("Ted Lasso Season 1 1080p").path), "excluded")
        XCTAssertTrue(fm.fileExists(atPath: movies.appendingPathComponent("Se7en (1995)/Se7en.1995.1080p.BluRay.mkv").path))
        XCTAssertNotEqual(listing(lib), before)

        // undo
        let undo = try engine(EngineArgs.splitUndo(runDir: runDir), home: home)
        XCTAssertTrue(undo.exit.succeeded, undo.exit.errorMessage ?? "")
        XCTAssertEqual(listing(lib), before, "undo restores the listing")
    }

    func testHealthWithoutFFmpegExits3() throws {
        let fm = FileManager.default
        let tmp = fm.temporaryDirectory.appendingPathComponent("pf-health-\(UUID().uuidString)")
        defer { try? fm.removeItem(at: tmp) }
        try fm.createDirectory(at: tmp.appendingPathComponent("lib"), withIntermediateDirectories: true)
        let r = try engine(EngineArgs.healthCheck(report: tmp.appendingPathComponent("lib").path, ffmpeg: "/nonexistent/ffmpeg"), home: tmp)
        XCTAssertEqual(r.exit.code, 3)
        XCTAssertNotNil(r.exit.errorMessage)
    }
}
