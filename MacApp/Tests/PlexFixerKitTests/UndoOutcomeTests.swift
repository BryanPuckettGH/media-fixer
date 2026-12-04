import XCTest
@testable import PlexFixerKit

/// After an undo the app must only say "everything is back" when something was put back
/// (or there was nothing to do) and nothing went wrong.
final class UndoOutcomeTests: XCTestCase {
    private func outcome(_ json: String) -> RunOutcome {
        let obj = try! JSONDecoder().decode([String: JSONValue].self, from: Data(json.utf8))
        return RunOutcome.from(object: obj, kind: .undo)
    }

    private let allBack = "Everything from that run is back in place"

    // MARK: intake ("moved_back", "problems")

    func testIntakeUndoDoneSummaryWithProblems() {
        // The done event of `plexfixer.intake undo --yes`.
        let o = outcome(#"{"event":"done","command":"undo","exit":0,"run_dir":"/r","preview":false,"summary":{"steps":3,"files":3,"moved_back":1,"problems":2}}"#)
        XCTAssertEqual(o.putBack, 1)
        XCTAssertEqual(o.problems, 2)
        XCTAssertFalse(o.headline.contains(allBack), o.headline)
        XCTAssertTrue(o.headline.contains("2 items could not be put back"), o.headline)
    }

    func testIntakeUndoResultFileListsProblems() {
        let o = outcome(#"{"kind":"intake-undo","run_dir":"/r","steps":2,"files":2,"moved_back":0,"problems":["A (2001)/A.mkv: something is already there","B.mkv: not found"]}"#)
        XCTAssertEqual(o.putBack, 0)
        XCTAssertEqual(o.problems, 2)
        XCTAssertEqual(o.failed, ["A (2001)/A.mkv: something is already there", "B.mkv: not found"])
        XCTAssertTrue(o.headline.hasPrefix("Nothing was put back"), o.headline)
    }

    func testIntakeUndoAllBack() {
        let o = outcome(#"{"summary":{"steps":3,"files":3,"moved_back":3,"problems":0}}"#)
        XCTAssertEqual(o.putBack, 3)
        XCTAssertEqual(o.problems, 0)
        XCTAssertTrue(o.headline.contains("Put back 3 items"), o.headline)
        XCTAssertTrue(o.headline.contains(allBack), o.headline)
    }

    func testIntakeUndoNothingToDo() {
        let o = outcome(#"{"summary":{"steps":0,"files":0,"moved_back":0,"problems":0}}"#)
        XCTAssertTrue(o.headline.contains("already in place"), o.headline)
    }

    // MARK: tidy ("renamed_back", "failed", "failed_items", "skipped_items")

    func testTidyUndoRawDoneEventWithFailures() {
        // AppModel falls back to the whole done event when the summary has no "moved"/"renamed".
        let o = outcome(#"{"event":"done","command":"undo","exit":1,"preview":false,"summary":{"files":4,"folders_to_remake":0,"folders_to_remove":1,"problems":1,"bad_lines":0,"renamed_back":2,"folders_remade":0,"folders_removed":1,"new_folders_not_empty":0,"failed":1,"undo_list_updated":true},"skipped_items":[{"src":"C (2003)/C.mkv","category":"","reason":"something else is there now"}],"failed_items":[{"src":"D (2004)/D.mkv","reason":"Permission denied"}]}"#)
        XCTAssertEqual(o.putBack, 2)
        XCTAssertEqual(o.problems, 2)
        XCTAssertEqual(o.failed, ["C (2003)/C.mkv (something else is there now)", "D (2004)/D.mkv (Permission denied)"])
        XCTAssertFalse(o.headline.contains(allBack), o.headline)
        XCTAssertTrue(o.headline.contains("Put back 2 items, but 2 items could not be put back"), o.headline)
    }

    func testTidyUndoSummaryOnlyNothingRenamedBack() {
        // Counts only, no lists: still must not claim everything is back.
        let o = outcome(#"{"files":3,"problems":0,"renamed_back":0,"failed":3}"#)
        XCTAssertEqual(o.putBack, 0)
        XCTAssertEqual(o.problems, 3)
        XCTAssertFalse(o.headline.contains(allBack), o.headline)
        XCTAssertTrue(o.headline.hasPrefix("Nothing was put back"), o.headline)
    }

    func testTidyUndoAllBack() {
        let o = outcome(#"{"summary":{"files":2,"problems":0,"renamed_back":2,"failed":0},"failed_items":[]}"#)
        XCTAssertEqual(o.putBack, 2)
        XCTAssertTrue(o.headline.contains(allBack), o.headline)
    }

    // MARK: artwork / info files ("moved", "left_alone", "failed" with "path")

    func testArtworkUndoResultFileWithPathItems() {
        let o = outcome(#"{"kind":"artwork-undo-result","run_dir":"/r","summary":{"moved":1,"left_alone":1,"failed":1,"interrupted":false},"moved":[{"path":"A (2001)/poster.jpg","to":"/r/x","size":10}],"left_alone":[{"path":"B (2002)/fanart.jpg","reason":"it was changed since"}],"failed":[{"path":"C (2003)/poster.jpg","reason":"could not move it"}]}"#)
        XCTAssertEqual(o.putBack, 1)
        XCTAssertEqual(o.problems, 2)
        XCTAssertEqual(o.failed, ["C (2003)/poster.jpg (could not move it)", "B (2002)/fanart.jpg (it was changed since)"])
        XCTAssertFalse(o.failed.contains { $0.hasPrefix("an item") })
        XCTAssertFalse(o.headline.contains(allBack), o.headline)
    }

    func testArtworkUndoDoneSummaryNothingMoved() {
        let o = outcome(#"{"event":"done","exit":1,"summary":{"moved":0,"left_alone":0,"failed":2,"interrupted":false}}"#)
        XCTAssertEqual(o.problems, 2)
        XCTAssertTrue(o.headline.hasPrefix("Nothing was put back"), o.headline)
    }

    func testArtworkUndoAllTakenOut() {
        let o = outcome(#"{"summary":{"moved":4,"left_alone":0,"failed":0,"interrupted":false},"moved":[{"path":"a"},{"path":"b"},{"path":"c"},{"path":"d"}],"left_alone":[],"failed":[]}"#)
        XCTAssertEqual(o.putBack, 4)
        XCTAssertTrue(o.headline.contains(allBack), o.headline)
    }

    // MARK: clean-up ("restored", "failed_items", "stays_items")

    func testCleanupUndoWithFailuresAndStays() {
        let o = outcome(#"{"event":"done","exit":1,"summary":{"items":3,"problems":0,"restored":1,"taken_out":0,"failed":1,"stays":1},"skipped_items":[],"failed_items":[{"src":"X (2000)/X.mkv","reason":"something with that name appeared"}],"stays_items":[{"src":"Y (2001)/Y.en.srt","reason":"the copy it came from could not be put back"}]}"#)
        XCTAssertEqual(o.putBack, 1)
        XCTAssertEqual(o.problems, 2)
        XCTAssertEqual(o.failed.count, 2)
        XCTAssertFalse(o.headline.contains(allBack), o.headline)
    }

    func testCleanupUndoAllRestored() {
        let o = outcome(#"{"summary":{"items":5,"problems":0,"restored":5,"failed":0,"stays":0}}"#)
        XCTAssertEqual(o.putBack, 5)
        XCTAssertTrue(o.headline.contains(allBack), o.headline)
    }

    // MARK: no information at all

    func testEmptyPayloadDoesNotClaimEverythingIsBack() {
        let o = outcome("{}")
        XCTAssertFalse(o.headline.contains(allBack), o.headline)
        XCTAssertFalse(o.headline.contains("already in place"), o.headline)
    }

    func testInterruptedUndoDoesNotClaimEverythingIsBack() {
        let o = outcome(#"{"interrupted":true,"summary":{"restored":2,"failed":0}}"#)
        XCTAssertFalse(o.headline.contains(allBack), o.headline)
    }

    // MARK: other kinds keep reading "failed" items

    func testCleanupApplyFailedItemsWithPathKey() {
        let obj = try! JSONDecoder().decode([String: JSONValue].self, from: Data(#"{"moved":2,"failed":[{"path":"Z/z.nfo","reason":"busy"}]}"#.utf8))
        let o = RunOutcome.from(object: obj, kind: .cleanup)
        XCTAssertEqual(o.moved, 2)
        XCTAssertEqual(o.failed, ["Z/z.nfo (busy)"])
    }
}

/// The Quality view's "Move to Trash" works on the rows a search left on screen,
/// the same as the file menu (.fileSelection) does.
final class QualityTrashSelectionTests: XCTestCase {
    func testHiddenSelectedRowsAreNotTrashed() {
        let rows = [("row-a", "A (2001)"), ("row-b", "B (2002)"), ("row-c", "C (2003)")]
        let unitOf = Dictionary(uniqueKeysWithValues: rows)
        let sel: Set = ["row-a", "row-c"]
        // A search now shows only A and B; C stays selected in the Table but is hidden.
        let visible: Set = ["row-a", "row-b"]
        let units = Set(SelectionMath.onlyVisible(sel, visible: visible).compactMap { unitOf[$0] })
        XCTAssertEqual(units, ["A (2001)"])
    }
}
