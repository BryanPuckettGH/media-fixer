import XCTest
@testable import PlexFixerKit

final class SelectionMathTests: XCTestCase {
    let order = ["a", "b", "c"]

    func testStepMovesAndClamps() {
        XCTAssertEqual(SelectionMath.step(order, from: "a", by: 1), "b")
        XCTAssertEqual(SelectionMath.step(order, from: "b", by: -1), "a")
        XCTAssertEqual(SelectionMath.step(order, from: "c", by: 1), "c")
        XCTAssertEqual(SelectionMath.step(order, from: "a", by: -1), "a")
    }

    func testStepWithoutCurrentStartsAtAnEnd() {
        XCTAssertEqual(SelectionMath.step(order, from: nil, by: 1), "a")
        XCTAssertEqual(SelectionMath.step(order, from: nil, by: -1), "c")
        XCTAssertEqual(SelectionMath.step(order, from: "gone", by: 1), "a")
        XCTAssertNil(SelectionMath.step([String](), from: "a", by: 1))
    }

    func testOnlyVisibleDropsHiddenRows() {
        let picked: Set = ["a", "hidden"]
        XCTAssertEqual(SelectionMath.onlyVisible(picked, visible: Set(order)), ["a"])
        XCTAssertEqual(SelectionMath.onlyVisible(picked, visible: nil), picked)
        XCTAssertEqual(SelectionMath.onlyVisible(picked, visible: []), [])
    }
}
