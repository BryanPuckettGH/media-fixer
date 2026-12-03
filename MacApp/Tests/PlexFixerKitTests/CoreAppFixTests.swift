import Foundation
import XCTest
@testable import PlexFixerKit

final class CoreAppFixTests: XCTestCase {

    // MARK: - takeLines / LineSplitter

    func testTakeLinesSplitsAndKeepsTail() {
        var buf = Data("one\r\ntwo\n\nthree".utf8)
        let lines = EventParser.takeLines(from: &buf).map { String(decoding: $0, as: UTF8.self) }
        XCTAssertEqual(lines, ["one", "two", ""])
        XCTAssertEqual(String(decoding: buf, as: UTF8.self), "three")
    }

    func testTakeLinesOnSlicedData() {
        // A Data slice does not start at index 0.
        let whole = Data("xxa\nb\nc".utf8)
        var buf = whole[2...]
        let lines = EventParser.takeLines(from: &buf).map { String(decoding: $0, as: UTF8.self) }
        XCTAssertEqual(lines, ["a", "b"])
        XCTAssertEqual(String(decoding: buf, as: UTF8.self), "c")
    }

    func testTakeLinesEmptyAndNoNewline() {
        var empty = Data()
        XCTAssertEqual(EventParser.takeLines(from: &empty), [])
        var partial = Data("abc".utf8)
        XCTAssertEqual(EventParser.takeLines(from: &partial), [])
        XCTAssertEqual(partial.count, 3)
    }

    func testLineSplitterAcrossChunks() {
        var s = LineSplitter()
        XCTAssertEqual(s.append(Data("{\"event\":".utf8)), [])
        XCTAssertEqual(s.append(Data("\"log\"}\r".utf8)), [])
        let got = s.append(Data("\nnext\nta".utf8)).map { String(decoding: $0, as: UTF8.self) }
        XCTAssertEqual(got, ["{\"event\":\"log\"}", "next"])
        XCTAssertEqual(s.append(Data("il".utf8)), [])
        XCTAssertEqual(s.finish().map { String(decoding: $0, as: UTF8.self) }, "tail")
        XCTAssertNil(s.finish())
    }

    func testCRSplitFromLFAcrossChunks() {
        var s = LineSplitter()
        XCTAssertEqual(s.append(Data("abc\r".utf8)), [])
        let got = s.append(Data("\n".utf8)).map { String(decoding: $0, as: UTF8.self) }
        XCTAssertEqual(got, ["abc"])
    }

    /// A 6 MB line (for example a big done event) fed in 64 KB chunks, the way a
    /// pipe delivers it. This was quadratic before.
    func testSixMegabyteLineIsFast() {
        let big = String(repeating: "a", count: 6 * 1024 * 1024)
        let payload = Data(("{\"event\":\"log\",\"message\":\"" + big + "\"}\nsmall\n").utf8)
        let chunk = 64 * 1024
        var s = LineSplitter()
        var lines: [Data] = []
        let start = Date()
        var i = 0
        while i < payload.count {
            let end = min(i + chunk, payload.count)
            lines += s.append(payload.subdata(in: i..<end))
            i = end
        }
        let elapsed = Date().timeIntervalSince(start)
        XCTAssertEqual(lines.count, 2)
        XCTAssertEqual(lines[0].count, payload.count - "small\n".count - 1)
        XCTAssertEqual(String(decoding: lines[1], as: UTF8.self), "small")
        XCTAssertNil(s.finish())
        XCTAssertLessThan(elapsed, 0.5, "splitting a 6 MB line took \(elapsed) s")
    }

    /// Many short lines in one buffer: one pass, one removal.
    func testManyLinesInOneBufferIsFast() {
        let one = "{\"event\":\"progress\",\"done\":1,\"total\":2}\n"
        var buf = Data(String(repeating: one, count: 100_000).utf8)
        let start = Date()
        let lines = EventParser.takeLines(from: &buf)
        let elapsed = Date().timeIntervalSince(start)
        XCTAssertEqual(lines.count, 100_000)
        XCTAssertTrue(buf.isEmpty)
        XCTAssertLessThan(elapsed, 1.0, "100,000 lines took \(elapsed) s")
    }

    func testBigDoneEventParses() {
        let big = String(repeating: "b", count: 2 * 1024 * 1024)
        let line = Data(("{\"event\":\"done\",\"command\":\"scan\",\"exit\":0,\"summary\":{\"note\":\"" + big + "\"}}\n").utf8)
        var s = LineSplitter()
        let lines = s.append(line)
        XCTAssertEqual(lines.count, 1)
        guard case .done(let d)? = EventParser.parse(data: lines[0]) else { return XCTFail("not a done event") }
        XCTAssertEqual(d.command, "scan")
        XCTAssertEqual(d.exit, 0)
    }

    // MARK: - LibraryPath (Trash safety)

    func testResolveAcceptsPlainRelativePaths() {
        XCTAssertEqual(LibraryPath.resolve("Movie (2000)/movie.mkv", root: "/lib/Movies")?.path, "/lib/Movies/Movie (2000)/movie.mkv")
        XCTAssertEqual(LibraryPath.resolve("Folder", root: "/lib/Movies/")?.path, "/lib/Movies/Folder")
        XCTAssertEqual(LibraryPath.resolve("Folder/", root: "/lib/Movies")?.path, "/lib/Movies/Folder")
        XCTAssertEqual(LibraryPath.resolve("..hidden name", root: "/lib")?.path, "/lib/..hidden name")
        XCTAssertEqual(LibraryPath.resolve("a.../b", root: "/lib")?.path, "/lib/a.../b")
    }

    func testResolveRejectsUnsafePaths() {
        let root = "/lib/Movies"
        for bad in ["", "/", "/etc/passwd", ".", "..", "./a", "a/./b", "../Other", "a/../../b", "a/..", "a/../b",
                    "//", "///x"] {
            XCTAssertNil(LibraryPath.resolve(bad, root: root), "should refuse \(bad.debugDescription)")
        }
    }

    func testResolveRejectsBadRoots() {
        XCTAssertNil(LibraryPath.resolve("a", root: ""))
        XCTAssertNil(LibraryPath.resolve("a", root: "relative/root"))
        XCTAssertNil(LibraryPath.resolve("a", root: "/"))
    }

    func testResolveRejectsSiblingWithSamePrefix() {
        // "/lib/Movies2" starts with "/lib/Movies" but is not inside it.
        XCTAssertNotNil(LibraryPath.resolve("x", root: "/lib/Movies"))
        XCTAssertFalse(LibraryPath.resolve("x", root: "/lib/Movies")!.path.hasPrefix("/lib/Movies2"))
    }

    func testResolveOnDiskRefusesSymlinkedParentOutsideLibrary() throws {
        let fm = FileManager.default
        let base = fm.temporaryDirectory.appendingPathComponent("core-app-fix-\(UUID().uuidString)")
        let lib = base.appendingPathComponent("Library")
        let outside = base.appendingPathComponent("Outside")
        try fm.createDirectory(at: lib.appendingPathComponent("Movie (2000)"), withIntermediateDirectories: true)
        try fm.createDirectory(at: outside, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: base) }
        try Data("x".utf8).write(to: outside.appendingPathComponent("precious.txt"))
        try Data("x".utf8).write(to: lib.appendingPathComponent("Movie (2000)/junk.txt"))
        try fm.createSymbolicLink(at: lib.appendingPathComponent("Escape"), withDestinationURL: outside)

        XCTAssertNotNil(LibraryPath.resolveOnDisk("Movie (2000)/junk.txt", root: lib.path))
        XCTAssertNotNil(LibraryPath.resolve("Escape/precious.txt", root: lib.path), "the plain check cannot see links")
        XCTAssertNil(LibraryPath.resolveOnDisk("Escape/precious.txt", root: lib.path))
        // The link itself is inside the library (trashing it moves only the link).
        XCTAssertNotNil(LibraryPath.resolveOnDisk("Escape", root: lib.path))
    }
}
