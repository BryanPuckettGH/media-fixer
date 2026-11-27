import XCTest
@testable import PlexFixerKit

final class PlanDecodingTests: XCTestCase {
    func testYearsInNameFindsEveryYear() {
        XCTAssertEqual(LibraryIndex.yearsInName("X-Men/X-Men 2 (2003)/X2.2003.1080p.mkv"), [2003])
        XCTAssertEqual(LibraryIndex.yearsInName("Blade Runner 2049 (2017)/a.mkv"), [2049, 2017])
        XCTAssertEqual(LibraryIndex.yearsInName("1917 (2019)/1917.mkv"), [1917, 2019])
    }

    func testTVApplyResultOutcome() {
        let obj = try! JSONDecoder().decode([String: JSONValue].self, from: Data(#"{"kind":"tv-apply-result","moved":40,"to_holding":8,"bytes_to_holding":76094014,"failed":[],"skipped":[],"interrupted":false}"#.utf8))
        let o = RunOutcome.from(object: obj, kind: .tv)
        XCTAssertEqual(o.moved, 8)
        XCTAssertEqual(o.renamed, 32)
        XCTAssertEqual(o.movedBytes, 76094014)
        XCTAssertTrue(o.headline.contains("renamed 32"))
    }

    func testToleratesMissingWrongAndExtraKeys() throws {
        let json = """
        {"root":"/tmp/Movies","brand_new_key":{"x":1},
         "scan":{"units":[
            {"id":"A (2000)/A.mkv","videos":[{"relpath":"A (2000)/A.mkv","size":"123"}],
             "probe":{"ok":true,"tier":1080.0,"width":"1920","height":1080,"bit_rate":5000000.5}},
            42,
            {"id":"B/B.mkv","videos":[]}
         ]},
         "groups":[{"group_id":"g","members":[{"unit_id":"A (2000)/A.mkv","action":"keep"}],"status":"auto"}],
         "operations":[{"op":"to_holding","src":"x.txt","category":"junk"}, "bad", {"op":"mkdir","dst":"C"}],
         "collections":{"C":["A (2000)/A.mkv", 7]},
         "summary":{"movies":2,"probed":false}}
        """
        let plan = try JSONDecoder().decode(Plan.self, from: Data(json.utf8))
        XCTAssertEqual(plan.scan.units.count, 2, "the broken element is skipped")
        XCTAssertEqual(plan.scan.units[0].videos.first?.size, 123)
        XCTAssertEqual(plan.scan.units[0].probe?.tier, 1080)
        XCTAssertEqual(plan.scan.units[0].probe?.width, 1920)
        XCTAssertEqual(plan.operations.count, 2)
        XCTAssertEqual(plan.operations.map(\.index), [0, 1])
        XCTAssertEqual(plan.collections["C"], ["A (2000)/A.mkv", "7"])
        XCTAssertFalse(plan.probed)
        XCTAssertEqual(plan.version, 1)
        let index = LibraryIndex(plan: plan)
        XCTAssertEqual(index.numbers.movies, 2)
        XCTAssertEqual(index.duplicates.count, 1)
    }

    func testDecodesTVPlanPerContract() throws {
        let json = """
        {"kind":"tv-plan","version":1,"root":"/tmp/TV","created_at":"2026-11-26T20:00:00","holding_dir":"/tmp/_Plex Fixer Holding",
         "settings":{},
         "shows":[{"id":"bluey","title":"Bluey","year":2018,"tvmaze_id":1,"tvdb_id":2,"current_folders":["Bluey S01"],
                   "target_folder":"Bluey (2018)",
                   "seasons":[{"season":1,"episodes":[
                      {"id":"e1","season":1,"episodes":[1,2],"title":"Magic Xylophone","current":"Bluey S01/bluey.s01e01.mkv",
                       "target":"Bluey (2018)/Season 01/Bluey (2018) - s01e01-e02 - Magic Xylophone.mkv","tier_label":"1080p",
                       "width":1920,"height":1080,"size_bytes":1000,"action":"keep","reason":""}]}]}],
         "duplicates":[{"key":"bluey|1|1","title":"Bluey s01e01","keeper_id":"e1","members":[{"id":"e1","action":"keep","reason":"best","tier_label":"1080p","size_bytes":1000}],"status":"auto"}],
         "operations":[{"op":"move","src":"a","dst":"b","reason":"tidy","unit_id":"e1","size_bytes":1000,"status":"auto","category":"organize"}],
         "not_episodes":[{"relpath":"Bluey S01/readme.txt","reason":"not a video"}],
         "junk":["Bluey S01/www.site.url"],
         "summary":{"episodes":1}}
        """
        let plan = try JSONDecoder().decode(TVPlan.self, from: Data(json.utf8))
        XCTAssertEqual(plan.shows.count, 1)
        let ep = try XCTUnwrap(plan.shows.first?.seasons.first?.episodes.first)
        XCTAssertEqual(ep.code, "S01E01-E02")
        XCTAssertTrue(ep.changed)
        XCTAssertEqual(plan.duplicates.first?.members.first?.tierLabel, "1080p")
        XCTAssertEqual(plan.notEpisodes.first?.reason, "not a video")
        XCTAssertEqual(plan.junk.first?.relpath, "Bluey S01/www.site.url")
        let index = TVIndex(plan: plan)
        XCTAssertEqual(index.renameCount, 1)
        XCTAssertEqual(plan.changedCount, 1)
    }

    func testSearchKeyFindsXMenAnyWay() {
        let key = SearchKey.make("X-Men: Days of Future Past", "2014")
        XCTAssertTrue(SearchKey.matches(key, query: "x men"))
        XCTAssertTrue(SearchKey.matches(key, query: "x-men"))
        XCTAssertTrue(SearchKey.matches(key, query: "xmen"))
        XCTAssertTrue(SearchKey.matches(key, query: ""))
        XCTAssertFalse(SearchKey.matches(key, query: "batman"))
        XCTAssertTrue(SearchKey.matches(SearchKey.make("Pokémon: Diamond and Pearl"), query: "pokemon"))
    }
}
