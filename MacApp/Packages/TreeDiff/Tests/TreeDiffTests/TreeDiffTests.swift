import XCTest
@testable import TreeDiff

final class TreeDiffTreeTests: XCTestCase {

    private func node(_ tree: TreeDiffTree, _ path: String, file: StaticString = #filePath, line: UInt = #line) -> TreeDiffNode? {
        guard let i = tree.index[path] else {
            XCTFail("No node at \(path)", file: file, line: line)
            return nil
        }
        return tree.nodes[i]
    }

    func testCollectionFolderIsNewAndCountsMovies() {
        var changes: [TreeDiffChange] = [TreeDiffChange(id: "c", before: "", after: "Harry Potter", kind: .create, isFolder: true)]
        for k in 1...8 {
            changes.append(TreeDiffChange(id: "m\(k)", before: "HP.\(k).2001.1080p-[YTS.MX]/HP.\(k).mp4",
                                          after: "Harry Potter/Film \(k) (200\(k))/Film \(k) (200\(k)).mp4", kind: .move))
        }
        let tree = TreeDiffTree(changes: changes)
        let hp = node(tree, "Harry Potter")
        XCTAssertEqual(hp?.kind, .create)
        XCTAssertEqual(hp?.videoCount, 8)
        XCTAssertEqual(TreeDiffText.folderCount(hp!, library: .movies), "8 movies")

        // Each film folder came out of one old YTS folder that disappears: it moved (into the collection).
        let film = node(tree, "Harry Potter/Film 3 (2003)")
        XCTAssertEqual(film?.kind, .move)
        XCTAssertEqual(film?.wasName, "HP.3.2001.1080p-[YTS.MX]")
        // ...and the video inside travelled with it, so it simply reads as renamed.
        let video = node(tree, "Harry Potter/Film 3 (2003)/Film 3 (2003).mp4")
        XCTAssertEqual(video?.kind, .rename)
        XCTAssertEqual(video?.wasName, "HP.3.mp4")
        XCTAssertNil(video?.movedFrom)
    }

    func testFinderOrderFoldersFirstNaturalNumbers() {
        let changes = ["Movie 10 (2010)/a.mkv", "Movie 2 (2002)/a.mkv", "zeta.mkv", "Alpha (1999)/a.mkv", "amelie (2001)/a.mkv"]
            .enumerated().map { TreeDiffChange(id: "\($0.offset)", before: $0.element, after: $0.element, kind: .unchanged) }
        let tree = TreeDiffTree(changes: changes)
        XCTAssertEqual(tree.roots.map { tree.nodes[$0].name },
                       ["Alpha (1999)", "amelie (2001)", "Movie 2 (2002)", "Movie 10 (2010)", "zeta.mkv"])
    }

    func testRenameInPlaceAndMoveFromSubfolder() {
        let changes = [
            TreeDiffChange(id: "1", before: "Inception.2010-[YTS.AM]/Inception.2010-[YTS.AM].mp4", after: "Inception (2010)/Inception (2010).mp4", kind: .move),
            TreeDiffChange(id: "2", before: "Inception.2010-[YTS.AM]/Subs/English.srt", after: "Inception (2010)/Inception (2010).en.srt", kind: .move),
            TreeDiffChange(id: "3", before: "Inception.2010-[YTS.AM]/www.YTS.AM.jpg", after: "", kind: .remove, note: "Advert"),
        ]
        let tree = TreeDiffTree(changes: changes)
        let folder = node(tree, "Inception (2010)")
        XCTAssertEqual(folder?.kind, .rename)
        XCTAssertEqual(folder?.wasName, "Inception.2010-[YTS.AM]")
        XCTAssertEqual(node(tree, "Inception (2010)/Inception (2010).mp4")?.kind, .rename)
        let subs = node(tree, "Inception (2010)/Inception (2010).en.srt")
        XCTAssertEqual(subs?.kind, .move)
        XCTAssertEqual(subs?.movedFrom, "Inception.2010-[YTS.AM]/Subs")
        XCTAssertEqual(subs?.fileType, .subtitle)
        XCTAssertEqual(tree.removed.count, 1)
        XCTAssertEqual(tree.removed.first?.name, "www.YTS.AM.jpg")
        XCTAssertEqual(tree.totals.removed, 1)
    }

    func testTVWordingAndExplicitFolderFlag() {
        var changes: [TreeDiffChange] = []
        for (s, e) in [(1, 1), (1, 2), (2, 1)] {
            let p = "Show (2008)/Season 0\(s)/Show (2008) - s0\(s)e0\(e).mkv"
            changes.append(TreeDiffChange(id: p, before: p, after: p, kind: .unchanged))
        }
        changes.append(TreeDiffChange(id: "x", before: "", after: "Show (2008)/Extras.Vol.2", kind: .create, isFolder: true))
        let tree = TreeDiffTree(changes: changes)
        XCTAssertEqual(TreeDiffText.folderCount(node(tree, "Show (2008)")!, library: .tvShows), "2 seasons · 3 episodes")
        XCTAssertEqual(TreeDiffText.folderCount(node(tree, "Show (2008)/Season 01")!, library: .tvShows), "2 episodes")
        XCTAssertEqual(node(tree, "Show (2008)/Extras.Vol.2")?.isFolder, true)
        XCTAssertEqual(node(tree, "Show (2008)/Extras.Vol.2")?.kind, .create)
    }

    func testSearchFold() {
        XCTAssertEqual(TreeDiffPaths.searchFold("Harry.Potter.and.the.Sorcerer's.Stone-[YTS.MX]"), "harry potter and the sorcerers stone yts mx")
        XCTAssertEqual(TreeDiffPaths.searchFold("Amélie (2001)"), "amelie 2001")
    }
}

@MainActor
final class TreeDiffModelTests: XCTestCase {

    private func sample() -> [TreeDiffChange] {
        [
            TreeDiffChange(id: "1", before: "", after: "Harry Potter", kind: .create, isFolder: true),
            TreeDiffChange(id: "2", before: "hp1/hp1.mkv", after: "Harry Potter/Sorcerer's Stone (2001)/Sorcerer's Stone (2001).mkv", kind: .move),
            TreeDiffChange(id: "3", before: "hp1/poster.jpg", after: "Harry Potter/Sorcerer's Stone (2001)/poster.jpg", kind: .move),
            TreeDiffChange(id: "4", before: "The Matrix (1999)/The Matrix (1999).mkv", after: "The Matrix (1999)/The Matrix (1999).mkv", kind: .unchanged),
            TreeDiffChange(id: "5", before: "Thumbs.db", after: "", kind: .remove),
        ]
    }

    private func names(_ m: TreeDiffModel) -> [String] {
        m.rows.map { row in
            switch row.content {
            case .node(let i): return m.tree.nodes[i].name
            case .holdingHeader: return "#holding"
            case .removed(let j): return "-" + m.tree.removed[j].name
            }
        }
    }

    func testSearchKeepsAncestorsVisible() {
        let m = TreeDiffModel(changes: sample(), options: TreeDiffOptions())
        XCTAssertEqual(names(m), ["Harry Potter", "The Matrix (1999)", "#holding", "-Thumbs.db"])
        m.searchText = "poster"
        XCTAssertEqual(names(m), ["Harry Potter", "Sorcerer's Stone (2001)", "poster.jpg"])
        m.searchText = ""
        XCTAssertEqual(names(m), ["Harry Potter", "The Matrix (1999)", "#holding", "-Thumbs.db"])
    }

    func testOnlyChangesAndExpandAll() {
        let m = TreeDiffModel(changes: sample(), options: TreeDiffOptions())
        m.expandAll()
        // Finder order inside a folder: "poster.jpg" before "Sorcerer's Stone (2001).mkv".
        XCTAssertEqual(names(m), ["Harry Potter", "Sorcerer's Stone (2001)", "poster.jpg", "Sorcerer's Stone (2001).mkv",
                                  "The Matrix (1999)", "The Matrix (1999).mkv", "#holding", "-Thumbs.db"])
        // The poster travelled with its folder, so it is not a change of its own.
        XCTAssertEqual(m.tree.nodes[m.tree.index["Harry Potter/Sorcerer's Stone (2001)/poster.jpg"]!].kind, .unchanged)
        m.onlyChanges = true
        XCTAssertEqual(names(m), ["Harry Potter", "Sorcerer's Stone (2001)", "Sorcerer's Stone (2001).mkv",
                                  "#holding", "-Thumbs.db"])
        m.collapseAll()
        XCTAssertEqual(names(m), ["Harry Potter", "#holding"])
    }

    func testTwentyThousandChangesStayFast() {
        var changes: [TreeDiffChange] = []
        for film in 1...6_700 {
            let messy = "Film.\(film).2001.1080p-[YTS.MX]"
            let tidy = film % 9 == 0 ? "Collection \(film / 90)/Film \(film) (2001)" : "Film \(film) (2001)"
            changes.append(TreeDiffChange(id: "\(film)a", before: "\(messy)/\(messy).mp4", after: "\(tidy)/Film \(film) (2001).mp4", kind: .move))
            changes.append(TreeDiffChange(id: "\(film)b", before: "\(messy)/\(messy).srt", after: "\(tidy)/Film \(film) (2001).en.srt", kind: .move))
            changes.append(TreeDiffChange(id: "\(film)c", before: "\(messy)/www.YTS.MX.jpg", after: "", kind: .remove))
        }
        let clock = ContinuousClock()
        var model: TreeDiffModel!
        let build = clock.measure { model = TreeDiffModel(changes: changes, options: TreeDiffOptions()) }
        let expand = clock.measure { model.expandAll() }
        let search = clock.measure { model.searchText = "film 4" }
        let clear = clock.measure { model.searchText = "" }
        print("TreeDiff 20k: build \(build), expand all \(expand) (\(model.rows.count) rows), search \(search), clear \(clear)")
        XCTAssertGreaterThan(model.rows.count, 20_000)
        XCTAssertLessThan(build, .seconds(5))
        XCTAssertLessThan(expand, .seconds(1))
        XCTAssertLessThan(search, .seconds(1))
    }
}
