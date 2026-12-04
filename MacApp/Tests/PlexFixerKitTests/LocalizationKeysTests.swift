import XCTest

/// en.lproj and es.lproj must carry the same keys (the English text) with the same
/// placeholders, or a renamed English string silently loses its Spanish translation.
final class LocalizationKeysTests: XCTestCase {
    private var resources: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Resources")
    }

    private func load(_ lang: String, _ table: String) throws -> [String: String] {
        let url = resources.appendingPathComponent("\(lang).lproj/\(table).strings")
        let dict = try PropertyListSerialization.propertyList(from: Data(contentsOf: url), format: nil)
        return try XCTUnwrap(dict as? [String: String], "\(lang)/\(table).strings is not a strings file")
    }

    private func placeholders(_ s: String) -> [String] {
        let re = try! NSRegularExpression(pattern: "%(?:\\d+\\$)?(?:lld|ld|d|@)")
        return re.matches(in: s, range: NSRange(s.startIndex..., in: s))
            .map { String(s[Range($0.range, in: s)!]).replacingOccurrences(of: #"\d+\$"#, with: "", options: .regularExpression) }
            .sorted()
    }

    func testEnglishAndSpanishHaveTheSameKeys() throws {
        for table in ["Localizable", "InfoPlist"] {
            let en = try load("en", table), es = try load("es", table)
            XCTAssertEqual(Set(en.keys).subtracting(es.keys).sorted(), [], "\(table): keys missing from es.lproj")
            XCTAssertEqual(Set(es.keys).subtracting(en.keys).sorted(), [], "\(table): keys only in es.lproj")
            for (key, value) in es where en[key] != nil {
                XCTAssertEqual(placeholders(value), placeholders(table == "Localizable" ? key : en[key]!),
                               "\(table): placeholders differ for \(key)")
            }
        }
    }

    func testSingularStringsAreGrammatical() throws {
        let en = try load("en", "Localizable")
        // A count of one must not be followed by plural verbs or pronouns.
        let slips = en.keys.filter { $0.hasPrefix("1 ") && $0.range(of: #"\b(they|their|were|need)\b"#, options: .regularExpression) != nil }
        XCTAssertEqual(slips.sorted(), [])
    }
}
