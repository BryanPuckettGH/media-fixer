import XCTest
@testable import PlexFixerKit

/// The same movie must be counted once, and the words must read right.
final class LibraryIndexCountTests: XCTestCase {
    private func index(_ json: String) throws -> LibraryIndex {
        LibraryIndex(plan: try JSONDecoder().decode(Plan.self, from: Data(json.utf8)))
    }

    private let unknownId = "Mystery Film/mystery.film.mkv"

    private var lookupPlan: String {
        """
        {"root":"/tmp/Movies",
         "scan":{"units":[
            {"id":"\(unknownId)","folder_relpath":"Mystery Film",
             "videos":[{"relpath":"\(unknownId)","size":100}]},
            {"id":"Odd (2001)/Odd.2001.mkv","folder_relpath":"Odd (2001)",
             "videos":[{"relpath":"Odd (2001)/Odd.2001.mkv","size":100}]}
         ],
         "skipped_dirs":[{"relpath":"incomplete","reason":"download folder","file_count":1,"size_bytes":10},
                         {"relpath":"tmm","reason":"hidden","file_count":3,"size_bytes":10}]},
         "identities":{"Odd (2001)/Odd.2001.mkv":{"title":"Odd","year":1999,"source":"nfo"}},
         "layout":[{"unit_id":"\(unknownId)","title":"Mystery Film","current_folder":"Mystery Film",
                    "target_folder":"Mystery Film (2010)","changed":true}],
         "needs_lookup":["\(unknownId)"]}
        """
    }

    func testOneUnidentifiedMovieIsListedOnlyUnderLookup() throws {
        let idx = try index("""
        {"root":"/tmp/Movies",
         "scan":{"units":[{"id":"\(unknownId)","folder_relpath":"Mystery Film",
                           "videos":[{"relpath":"\(unknownId)","size":100}]}]},
         "needs_lookup":["\(unknownId)"]}
        """)
        XCTAssertEqual(idx.needsLookup.map(\.id), [unknownId])
        XCTAssertEqual(idx.leftAlone.map(\.id), [])
    }

    func testLookupAndLeftAloneAreDisjointButTidyStillKeepsTheNames() throws {
        let idx = try index(lookupPlan)
        let lookups = Set(idx.needsLookup.map(\.id))
        let left = Set(idx.leftAlone.map(\.id))
        XCTAssertTrue(lookups.isDisjoint(with: left))
        XCTAssertEqual(left, ["Odd (2001)/Odd.2001.mkv"], "a real leave-alone reason is still listed")
        // The tidy still leaves the unidentified movie alone.
        XCTAssertNotNil(LibraryIndex.tidySkips(idx.plan)[unknownId])
        let row = try XCTUnwrap(idx.layout.first { $0.id == unknownId })
        XCTAssertFalse(row.willRename)
        XCTAssertEqual(idx.numbers.foldersToTidy, 0)
        XCTAssertEqual(idx.numbers.foldersKeptAsIs, 1)
        // The badge (lookups + left alone) counts each movie once.
        XCTAssertEqual(idx.needsLookup.count + idx.leftAlone.count, 2)
        XCTAssertEqual(idx.leftAlone.first?.folder, "Odd (2001)")
        XCTAssertEqual(idx.needsLookup.first?.folder, "Mystery Film")
    }

    func testFileCountIsPlural() throws {
        let idx = try index(lookupPlan)
        let byId = Dictionary(uniqueKeysWithValues: idx.skipped.map { ($0.id, $0.extra) })
        XCTAssertEqual(byId["incomplete"], ["1 file"])
        XCTAssertEqual(byId["tmm"], ["3 files"])
    }

    func testFilePathsCoverEveryPartOfAMovie() throws {
        let idx = try index("""
        {"root":"/tmp/Movies",
         "scan":{"units":[
            {"id":"Heat (1995)/Heat.cd1.avi","folder_relpath":"Heat (1995)","shared_folder":false,
             "videos":[{"relpath":"Heat (1995)/Heat.cd1.avi","size":1},{"relpath":"Heat (1995)/Heat.cd2.avi","size":1}]},
            {"id":"Mixed/Alien.cd1.avi","folder_relpath":"Mixed","shared_folder":true,
             "videos":[{"relpath":"Mixed/Alien.cd1.avi","size":1},{"relpath":"Mixed/Alien.cd2.avi","size":1}]},
            {"id":"Loose.cd1.avi","folder_relpath":"","shared_folder":true,
             "videos":[{"relpath":"Loose.cd1.avi","size":1},{"relpath":"Loose.cd2.avi","size":1}]},
            {"id":"Odd/Root.cd1.avi","folder_relpath":"","shared_folder":false,
             "videos":[{"relpath":"Odd/Root.cd1.avi","size":1},{"relpath":"Odd/Root.cd2.avi","size":1}]}
         ]}}
        """)
        // Its own folder: the whole movie folder goes.
        XCTAssertEqual(idx.filePaths(forUnit: "Heat (1995)/Heat.cd1.avi"), ["Heat (1995)"])
        XCTAssertTrue(idx.trashesFolder(forUnit: "Heat (1995)/Heat.cd1.avi"))
        // A shared folder: both parts, never the folder.
        XCTAssertEqual(idx.filePaths(forUnit: "Mixed/Alien.cd1.avi"), ["Mixed/Alien.cd1.avi", "Mixed/Alien.cd2.avi"])
        XCTAssertFalse(idx.trashesFolder(forUnit: "Mixed/Alien.cd1.avi"))
        // Loose in the library: never the library itself.
        XCTAssertEqual(idx.filePaths(forUnit: "Loose.cd1.avi"), ["Loose.cd1.avi", "Loose.cd2.avi"])
        XCTAssertEqual(idx.filePaths(forUnit: "Odd/Root.cd1.avi"), ["Odd/Root.cd1.avi", "Odd/Root.cd2.avi"])
        XCTAssertFalse(idx.filePaths(forUnit: "Odd/Root.cd1.avi").contains(""))
        // Not a movie (a skipped folder): the path itself.
        XCTAssertEqual(idx.filePaths(forUnit: "incomplete"), ["incomplete"])
        // Several ids (two problem rows for one movie): no repeats.
        XCTAssertEqual(idx.filePaths(forUnits: ["Heat (1995)/Heat.cd1.avi", "Heat (1995)/Heat.cd1.avi", "Mixed/Alien.cd1.avi"]),
                       ["Heat (1995)", "Mixed/Alien.cd1.avi", "Mixed/Alien.cd2.avi"])
    }

    func testAFolderHoldingAnotherMovieIsNeverTrashedWhole() throws {
        let outer = "The Good Dinosaur (2015) 1080p/Good.Dinosaur.mkv"
        let inner = "The Good Dinosaur (2015) 1080p/The Great Debaters (2007) 720p/Debaters.mkv"
        let held = "Keeper (2001)/Keeper.mkv"
        let idx = try index("""
        {"root":"/tmp/Movies",
         "scan":{"units":[
            {"id":"\(outer)","folder_relpath":"The Good Dinosaur (2015) 1080p","shared_folder":false,
             "videos":[{"relpath":"\(outer)","size":1}]},
            {"id":"\(inner)","folder_relpath":"The Good Dinosaur (2015) 1080p/The Great Debaters (2007) 720p",
             "container_relpath":"The Good Dinosaur (2015) 1080p","shared_folder":false,
             "videos":[{"relpath":"\(inner)","size":1}]},
            {"id":"\(held)","folder_relpath":"Keeper (2001)","shared_folder":false,
             "videos":[{"relpath":"\(held)","size":1}]}
         ],
         "skipped_dirs":[{"relpath":"Keeper (2001)/Season 1","reason":"tv","file_count":1,"size_bytes":1}]}}
        """)
        // The outer movie goes on its own; the movie inside it stays.
        XCTAssertEqual(idx.filePaths(forUnit: outer), [outer])
        XCTAssertFalse(idx.trashesFolder(forUnit: outer))
        // The inner movie has a folder of its own.
        XCTAssertEqual(idx.filePaths(forUnit: inner), ["The Good Dinosaur (2015) 1080p/The Great Debaters (2007) 720p"])
        // A left-alone folder inside the movie folder is not swept along.
        XCTAssertEqual(idx.filePaths(forUnit: held), [held])
    }

    func testFFprobeErrorsReadAsPlainEnglish() throws {
        let plain = LibraryIndex.damagedFileText
        XCTAssertEqual(LibraryIndex.plainQualityDetail("could not be read: Invalid data found when processing input", problem: "unreadable"), plain)
        XCTAssertEqual(LibraryIndex.plainQualityDetail("could not be read: moov atom not found", problem: "unreadable"), plain)
        XCTAssertEqual(LibraryIndex.plainQualityDetail("could not be read", problem: "unreadable"), plain)
        let timeout = "checking this file took too long; it may be damaged, or the network was slow"
        XCTAssertEqual(LibraryIndex.plainQualityDetail(timeout, problem: "unreadable"), timeout)
        let low = "640x272 (SD), below the 720p minimum; this is the only copy"
        XCTAssertEqual(LibraryIndex.plainQualityDetail(low, problem: "very_low_resolution"), low)

        let idx = try index("""
        {"root":"/tmp/Movies",
         "scan":{"units":[{"id":"Bad (2001)/Bad.mkv","folder_relpath":"Bad (2001)",
                           "videos":[{"relpath":"Bad (2001)/Bad.mkv","size":10}],"probe":{"ok":false,"error":"Invalid data found when processing input"}}]},
         "quality_flags":[{"unit_id":"Bad (2001)/Bad.mkv","problem":"unreadable",
                           "detail":"could not be read: Invalid data found when processing input","suggested_action":"review"}]}
        """)
        XCTAssertEqual(idx.quality.first?.detail, plain)
    }

    func testMissingArtworkChips() {
        XCTAssertEqual(LibraryIndex.artChips(LibraryIndex.artTypes), ["Missing all pictures"])
        XCTAssertEqual(LibraryIndex.artChips(["fanart", "clearlogo", "discart"]), ["fan art", "clear logo", "disc art"])
        XCTAssertEqual(LibraryIndex.artChips(["poster"]), ["poster"])
    }
}
