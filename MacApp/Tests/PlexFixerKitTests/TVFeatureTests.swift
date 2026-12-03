import XCTest
@testable import PlexFixerKit

final class TVFeatureTests: XCTestCase {
    /// tests/fixtures/episodes_missing/missing-episodes.json, written by the real engine
    /// (build_report on the fixture tv-plan.json and the saved TVmaze answers, today = 2010-06-01).
    private func fixtureURL(_ name: String) -> URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()      // PlexFixerKitTests
            .deletingLastPathComponent()      // Tests
            .deletingLastPathComponent()      // MacApp
            .deletingLastPathComponent()      // project
            .appendingPathComponent("tests/fixtures/episodes_missing")
            .appendingPathComponent(name)
    }

    func testDecodesMissingEpisodesFixture() throws {
        let report = try MissingEpisodesReport.load(from: fixtureURL("missing-episodes.json"))
        XCTAssertEqual(report.kind, "missing-episodes")
        XCTAssertEqual(report.today, "2010-06-01")
        XCTAssertTrue(report.credit.contains("TVmaze"))
        XCTAssertTrue(report.credit.contains("CC BY-SA"))
        XCTAssertFalse(report.includeSpecials)
        XCTAssertEqual(report.shows.count, 4)
        XCTAssertEqual(report.summary.missingAired, 110)
        XCTAssertEqual(report.summary.incompleteShows, 1)
        XCTAssertEqual(report.summary.notSure, 1)
        XCTAssertEqual(report.summary.notFound, 1)
        XCTAssertEqual(report.summary.unknownPresent, 1)

        let office = try XCTUnwrap(report.incompleteShows.first)
        XCTAssertEqual(office.title, "The Office (US)")
        XCTAssertEqual(office.status, .incomplete)
        XCTAssertEqual(office.missingAired, 110)
        XCTAssertEqual(office.seasonsWithGaps.reduce(0) { $0 + $1.missing.count }, 110)
        let s2 = try XCTUnwrap(office.seasons.first { $0.season == 2 })
        XCTAssertEqual(s2.have, 10)
        XCTAssertEqual(s2.totalAired, 22)
        XCTAssertFalse(s2.complete)
        let booze = try XCTUnwrap(s2.missing.first)
        XCTAssertEqual(booze.code, "S02E11")
        XCTAssertEqual(booze.title, "Booze Cruise")
        XCTAssertEqual(booze.airdate, "2006-01-05")
        XCTAssertTrue(office.seasons.contains { $0.notInLibrary })
        XCTAssertFalse(office.upcoming.isEmpty)

        let bb = try XCTUnwrap(report.shows.first { $0.title == "Breaking Bad" })
        XCTAssertEqual(bb.status, .complete)
        XCTAssertEqual(bb.unknownPresent.first?.code, "S05E17")
        XCTAssertEqual(bb.unknownPresent.first?.files.count, 1)
        XCTAssertEqual(report.misnumberedShows.map(\.title), ["Breaking Bad"])

        let notSure = report.notSureShows.map(\.status)
        XCTAssertEqual(Set(notSure), [.notSure, .notFound])
        let guess = try XCTUnwrap(report.shows.first { $0.status == .notSure }?.possibleMatch)
        XCTAssertEqual(guess.tvmazeId, 526)

        let text = report.plainTextList()
        XCTAssertTrue(text.contains("S02E11  Booze Cruise  (2006-01-05)"))
        XCTAssertTrue(text.hasSuffix(report.credit))
    }

    func testMissingEpisodesToleratesOddShapes() throws {
        let json = #"{"shows":[{"title":"X","seasons":[{"season":0,"missing":[{"episode":null,"title":"Special","tvmaze_season":3}]}],"upcoming":"nope"}, 7],"summary":{"missing_aired":"1"}}"#
        let report = try JSONDecoder().decode(MissingEpisodesReport.self, from: Data(json.utf8))
        XCTAssertEqual(report.shows.count, 1)
        XCTAssertEqual(report.credit, MissingEpisodesReport.defaultCredit)
        XCTAssertEqual(report.shows[0].seasons[0].label, "Specials")
        XCTAssertEqual(report.shows[0].seasons[0].missing[0].code, "S00")
        XCTAssertTrue(report.shows[0].upcoming.isEmpty)
        XCTAssertEqual(report.shows[0].status, .unknown)
    }

    func testMissingEpisodesArgs() {
        let a = EngineArgs.missingEpisodes(report: "/r/tv", cacheDir: "/h/cache/tvmaze", includeSpecials: true)
        XCTAssertEqual(Array(a.prefix(4)), ["-B", "-m", "plexfixer.episodes_missing", "/r/tv"])
        XCTAssertTrue(a.contains("--json-progress"))
        XCTAssertTrue(a.contains("--include-specials"))
        let i = try! XCTUnwrap(a.firstIndex(of: "--cache-dir"))
        XCTAssertEqual(a[i + 1], "/h/cache/tvmaze")
        XCTAssertFalse(EngineArgs.missingEpisodes(report: "/r/tv", cacheDir: "/c").contains("--include-specials"))
        XCTAssertEqual(EngineArgs.tvmazeCacheDir(home: URL(fileURLWithPath: "/h")).path, "/h/cache/tvmaze")
    }

    func testTVApplyArgs() {
        let a = EngineArgs.tvApply(report: "/r/tv", excludeFile: "/s/ex.json", approveFile: "/s/ap.json")
        XCTAssertEqual(a, ["-B", "-m", "plexfixer.tv", "apply", "/r/tv", "--approve", "/s/ap.json",
                           "--exclude", "/s/ex.json", "--yes", "--json-progress"])
        let b = EngineArgs.tvApply(report: "/r/tv", excludeFile: nil, approveFile: nil)
        XCTAssertFalse(b.contains("--approve"))
        XCTAssertFalse(b.contains("--exclude"))
        XCTAssertTrue(b.contains("--yes"))
    }

    func testReviewGroups() throws {
        let json = """
        {"kind":"tv-plan","root":"/tmp/TV","shows":[],
         "operations":[
           {"op":"move","src":"Show/s01e01.mkv","dst":"Show (2020)/Season 01/Show (2020) - s01e01.mkv","reason":"rename/move to Plex's layout (two possible episode numbers)","unit_id":"Show/s01e01.mkv","status":"review","category":"organize"},
           {"op":"move","src":"Show/s01e01.srt","dst":"Show (2020)/Season 01/Show (2020) - s01e01.en.srt","reason":"follows its episode","unit_id":"Show/s01e01.mkv","status":"review","category":"organize"},
           {"op":"to_holding","src":"Show/copy.mkv","dst":"Show/copy.mkv","reason":"another copy. Please check: not checked with ffprobe","unit_id":"Show/copy.mkv","status":"review","category":"duplicate"},
           {"op":"to_holding","src":"junk.nfo","dst":"junk.nfo","reason":"release-site junk","unit_id":"junk.nfo","status":"auto","category":"junk"},
           {"op":"mkdir","dst":"Show (2020)","status":"review"}
         ]}
        """
        let plan = try JSONDecoder().decode(TVPlan.self, from: Data(json.utf8))
        let groups = plan.reviewGroups
        XCTAssertEqual(groups.map(\.kind), [.unsureName, .duplicate])
        let ep = try XCTUnwrap(groups.first?.items.first)
        XCTAssertEqual(ep.approvalKey, "Show/s01e01.mkv")
        XCTAssertEqual(ep.operations.count, 2, "the subtitle follows its episode")
        XCTAssertEqual(ep.reason, "two possible episode numbers")
        XCTAssertEqual(groups[1].items.map(\.approvalKey), ["Show/copy.mkv"])
    }

    func testLooseEpisodesWording() throws {
        let json = #"{"title":"Bluey","current_folders":["","Bluey S01"],"target_folder":"Bluey (2018)","seasons":[]}"#
        let show = try JSONDecoder().decode(TVShow.self, from: Data(json.utf8))
        XCTAssertEqual(show.currentPlaces, "Bluey S01 · loose in the TV folder")
        XCTAssertFalse(show.currentPlaces.contains("top of the TV folder"))
    }
}
