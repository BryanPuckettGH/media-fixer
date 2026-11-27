import SwiftUI
import XCTest
@testable import DuplicateCompare

final class DuplicateCompareTests: XCTestCase {
    private let en = Locale(identifier: "en_US_POSIX")

    private func copy(_ id: String, _ decision: DuplicateCopy.Decision, size: Int64,
                      width: Int = 1920, height: Int = 1080, bitrate: Double? = 10,
                      duration: Double? = 7_200) -> DuplicateCopy {
        DuplicateCopy(id: id, path: "/Movies/\(id).mkv", resolutionLabel: "1080p",
                      width: width, height: height, bitrateMbps: bitrate,
                      sizeBytes: size, durationSeconds: duration, decision: decision, reason: "test")
    }

    func testBytesFormatting() {
        XCTAssertEqual(DCFormat.bytes(6_234_000_000, locale: en), "6.2 GB")
        XCTAssertEqual(DCFormat.bytes(17_267_000_000, locale: en), "17.3 GB")
        XCTAssertEqual(DCFormat.bytes(143_000_000_000, locale: en), "143 GB")
        XCTAssertEqual(DCFormat.bytes(850_000_000, locale: en), "850 MB")
        XCTAssertEqual(DCFormat.bytes(1_400_000_000_000, locale: en), "1.4 TB")
        XCTAssertEqual(DCFormat.bytes(0, locale: en), "0 bytes")
        XCTAssertEqual(DCFormat.bytes(-5, locale: en), "0 bytes")
    }

    func testBitrateDurationAndDimensions() {
        XCTAssertEqual(DCFormat.bitrate(48.62, locale: en), "48.6 Mb/s")
        XCTAssertEqual(DCFormat.bitrate(104.6, locale: en), "105 Mb/s")
        XCTAssertEqual(DCFormat.duration(9_660), "2h 41m")
        XCTAssertEqual(DCFormat.duration(7_200), "2h")
        XCTAssertEqual(DCFormat.duration(2_880), "48m")
        XCTAssertEqual(DCFormat.durationDelta(3_000), "+50 min")
        XCTAssertEqual(DCFormat.durationDelta(-720), "\u{2212}12 min")
        XCTAssertEqual(DCFormat.dimensions(width: 3840, height: 1600), "3840 \u{00D7} 1600")
        XCTAssertEqual(DCFormat.dimensions(width: 0, height: 0), "Unknown")
    }

    func testSuggestedIncludedAndBytesFreed() {
        let copies = [
            copy("keep", .keep, size: 50),
            copy("remove", .remove, size: 20),
            copy("check", .check, size: 10),
        ]
        XCTAssertEqual(DuplicateCopy.suggestedIncluded(copies), ["remove"])
        XCTAssertEqual(DuplicateCopy.bytesFreed(copies, included: ["remove", "check"]), 30)
        // A kept copy never counts, even when its id is in the set.
        XCTAssertEqual(DuplicateCopy.bytesFreed(copies, included: ["keep", "remove"]), 20)
        XCTAssertEqual(DuplicateCopy.bytesFreed(copies, included: []), 0)
    }

    func testDisplayOrderPutsKeeperFirst() {
        let copies = [
            copy("r1", .remove, size: 1),
            copy("k", .keep, size: 1),
            copy("c", .check, size: 1),
            copy("r2", .remove, size: 1),
        ]
        XCTAssertEqual(copies.displayOrdered.map(\.id), ["k", "c", "r1", "r2"])
    }

    func testMetricsScaleToBestCopy() {
        let copies = [
            copy("4k", .keep, size: 60, width: 3840, height: 1600, bitrate: 48, duration: 9_660),
            copy("720", .remove, size: 6, width: 1280, height: 544, bitrate: nil, duration: 9_000),
        ]
        let metrics = GroupMetrics(copies)
        XCTAssertEqual(metrics.pictureFraction(copies[0]), 1)
        XCTAssertEqual(metrics.pictureFraction(copies[1])!, (1280.0 * 544) / (3840 * 1600), accuracy: 1e-9)
        XCTAssertNil(metrics.bitrateFraction(copies[1]))
        XCTAssertEqual(metrics.sizeFraction(copies[1])!, 0.1, accuracy: 1e-9)
        XCTAssertTrue(metrics.isBestPicture(copies[0]))
        XCTAssertFalse(metrics.isBestPicture(copies[1]))
        XCTAssertNil(metrics.durationDelta(copies[0]))
        XCTAssertEqual(metrics.durationDelta(copies[1]), -660)
    }

    func testMembershipBinding() {
        var storage: Set<String> = ["a"]
        let binding = Binding<Set<String>>(get: { storage }, set: { storage = $0 })
        let b = binding.membership(of: "b")
        XCTAssertFalse(b.wrappedValue)
        b.wrappedValue = true
        XCTAssertEqual(storage, ["a", "b"])
        binding.membership(of: "a").wrappedValue = false
        XCTAssertEqual(storage, ["b"])
    }

    func testMonogram() {
        XCTAssertEqual(PosterThumb.monogram(for: "Harry Potter and the Chamber of Secrets"), "HP")
        XCTAssertEqual(PosterThumb.monogram(for: "The Lord of the Rings: The Fellowship of the Ring"), "LR")
        XCTAssertEqual(PosterThumb.monogram(for: "Inception"), "I")
        XCTAssertEqual(PosterThumb.monogram(for: "!!"), "?")
    }
}
