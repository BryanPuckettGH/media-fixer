import SwiftUI

// Internal helpers shared by the card and the row: colours, spacing, text formatting, group maths.

// MARK: - Decision styling

extension DuplicateCopy.Decision {

    /// Display order inside a group: the keeper first, then copies that need a look, then removals.
    var rank: Int {
        switch self {
        case .keep: return 0
        case .check: return 1
        case .remove: return 2
        }
    }

    var chipTitle: String {
        switch self {
        case .keep: return "KEEP"
        case .remove: return "REMOVE"
        case .check: return "CHECK"
        }
    }

    var spokenName: String {
        switch self {
        case .keep: return "Keep"
        case .remove: return "Remove"
        case .check: return "Needs a look"
        }
    }

    var symbolName: String {
        switch self {
        case .keep: return "checkmark.seal.fill"
        case .remove: return "archivebox.fill"
        case .check: return "exclamationmark.triangle.fill"
        }
    }

    /// Green / red / orange for fills: borders, tinted backgrounds and icons.
    func tint(_ scheme: ColorScheme) -> Color {
        let dark = scheme == .dark
        switch self {
        case .keep:
            return dark ? Color(red: 0.33, green: 0.85, blue: 0.49) : Color(red: 0.11, green: 0.57, blue: 0.27)
        case .remove:
            return dark ? Color(red: 1.00, green: 0.46, blue: 0.43) : Color(red: 0.83, green: 0.18, blue: 0.16)
        case .check:
            return dark ? Color(red: 1.00, green: 0.70, blue: 0.26) : Color(red: 0.84, green: 0.43, blue: 0.00)
        }
    }

    /// The colour for text and solid chips. In light mode it is darker than `tint`, so text keeps
    /// about 4.5:1 contrast or better on white, on the tile grey and on its own tinted fill
    /// (the light tints alone measure 2.7 to 4.2:1). In dark mode the bright tint already passes.
    func ink(_ scheme: ColorScheme) -> Color {
        guard scheme == .light else { return tint(scheme) }
        switch self {
        case .keep: return Color(red: 0.04, green: 0.43, blue: 0.18)
        case .remove: return Color(red: 0.72, green: 0.11, blue: 0.10)
        case .check: return Color(red: 0.60, green: 0.28, blue: 0.00)
        }
    }
}

// MARK: - Palette and spacing

/// Solid colours (no materials) so the views render identically on screen and in ImageRenderer.
struct DCPalette {
    let scheme: ColorScheme
    init(_ scheme: ColorScheme) { self.scheme = scheme }

    private var dark: Bool { scheme == .dark }

    var card: Color { dark ? Color(red: 0.115, green: 0.115, blue: 0.127) : Color.white }
    var tile: Color { dark ? Color.white.opacity(0.05) : Color(red: 0.962, green: 0.962, blue: 0.972) }
    var stroke: Color { dark ? Color.white.opacity(0.10) : Color.black.opacity(0.08) }
    var hairline: Color { dark ? Color.white.opacity(0.08) : Color.black.opacity(0.07) }
    var track: Color { dark ? Color.white.opacity(0.10) : Color.black.opacity(0.07) }
    var shadow: Color { dark ? Color.black.opacity(0.45) : Color.black.opacity(0.07) }
    /// One calm slate for every comparison bar. The decision colour lives in the chip and the
    /// border, and a bigger file is a cost rather than a score, so bars stay neutral.
    var bar: Color { dark ? Color(red: 0.74, green: 0.76, blue: 0.82) : Color(red: 0.38, green: 0.40, blue: 0.46) }
    /// Text colour on a fill of `Color.primary`, or on a solid decision chip.
    var inverseText: Color { dark ? Color.black : Color.white }
}

/// Layout spacing on an 8-point grid, with 4-point steps for fine adjustments.
enum DCSpace {
    static let xxs: CGFloat = 2
    static let xs: CGFloat = 4
    static let s: CGFloat = 8
    static let m: CGFloat = 12
    static let l: CGFloat = 16
    static let xl: CGFloat = 24
}

// MARK: - Formatting

enum DCFormat {

    /// Finder-style decimal sizes: "6.2 GB", "143 GB", "850 MB", "1.4 TB".
    static func bytes(_ bytes: Int64, locale: Locale = .current) -> String {
        let value = Double(max(0, bytes))
        let units: [(scale: Double, name: String)] = [(1e12, "TB"), (1e9, "GB"), (1e6, "MB"), (1e3, "KB")]
        for unit in units where value >= unit.scale {
            let scaled = value / unit.scale
            let digits = (unit.name == "TB" || unit.name == "GB") && scaled < 99.95 ? 1 : 0
            return "\(number(scaled, digits: digits, locale: locale)) \(unit.name)"
        }
        let whole = max(0, bytes)
        return whole == 1 ? "1 byte" : "\(whole) bytes"
    }

    /// "48.6 Mb/s", "105 Mb/s".
    static func bitrate(_ mbps: Double, locale: Locale = .current) -> String {
        "\(number(mbps, digits: mbps < 99.95 ? 1 : 0, locale: locale)) Mb/s"
    }

    /// "2h 41m", "48m", "2h".
    static func duration(_ seconds: Double) -> String {
        let minutes = Int((max(0, seconds) / 60).rounded())
        let hours = minutes / 60
        let rest = minutes % 60
        if hours > 0 { return rest > 0 ? "\(hours)h \(rest)m" : "\(hours)h" }
        if minutes > 0 { return "\(minutes)m" }
        return "\(Int(max(0, seconds).rounded()))s"
    }

    /// "+50 min" / "−12 min" (true minus sign).
    static func durationDelta(_ seconds: Double) -> String {
        let minutes = Int((abs(seconds) / 60).rounded())
        return (seconds >= 0 ? "+" : "\u{2212}") + "\(minutes) min"
    }

    /// "3840 × 1600", or "Unknown".
    static func dimensions(width: Int, height: Int) -> String {
        guard width > 0, height > 0 else { return "Unknown" }
        return "\(width) \u{00D7} \(height)"
    }

    /// "1 copy", "3 copies".
    static func copies(_ count: Int) -> String {
        count == 1 ? "1 copy" : "\(count) copies"
    }

    private static func number(_ value: Double, digits: Int, locale: Locale) -> String {
        value.formatted(.number.precision(.fractionLength(digits)).locale(locale))
    }
}

// MARK: - Copy helpers

extension DuplicateCopy {
    var pixelCount: Double { Double(max(0, width)) * Double(max(0, height)) }

    /// The resolution label, or "Unknown" when the app passed an empty one.
    var displayResolution: String {
        let label = resolutionLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        return label.isEmpty ? "Unknown" : label
    }

    /// "4K HDR10", "1080p", or `nil` when neither the resolution nor the HDR format is known.
    var qualitySummary: String? {
        let parts = [resolutionLabel, hdr ?? ""]
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " ")
    }

    /// The file name, for menus and labels ("Inception (2010).mkv").
    var fileName: String {
        let name = (path as NSString).lastPathComponent
        return name.isEmpty ? path : name
    }
}

// MARK: - Group maths

/// The best value of each metric in a group, so every bar is scaled to the best copy.
struct GroupMetrics {
    let maxPixels: Double
    let maxBitrate: Double
    let maxSize: Double
    let referenceDuration: Double?
    let keeperID: String?
    /// True when at least one copy has a known picture smaller than the best one. When every
    /// known picture ties, no copy is singled out as the best picture.
    let hasPictureWinner: Bool

    init(_ copies: [DuplicateCopy]) {
        let best = copies.map(\.pixelCount).max() ?? 0
        maxPixels = best
        maxBitrate = copies.compactMap(\.bitrateMbps).max() ?? 0
        maxSize = copies.map { Double($0.sizeBytes) }.max() ?? 0
        hasPictureWinner = copies.contains { $0.pixelCount > 0 && $0.pixelCount < best }
        let keeper = copies.first { $0.decision == .keep && $0.durationSeconds != nil }
            ?? copies.first { $0.decision == .keep }
        keeperID = keeper?.id
        referenceDuration = keeper?.durationSeconds ?? copies.compactMap(\.durationSeconds).max()
    }

    func pictureFraction(_ copy: DuplicateCopy) -> Double? { Self.fraction(copy.pixelCount, of: maxPixels) }
    func bitrateFraction(_ copy: DuplicateCopy) -> Double? { copy.bitrateMbps.flatMap { Self.fraction($0, of: maxBitrate) } }
    func sizeFraction(_ copy: DuplicateCopy) -> Double? { Self.fraction(Double(copy.sizeBytes), of: maxSize) }

    /// The copy (or copies) with the sharpest picture, but only when another copy is smaller.
    func isBestPicture(_ copy: DuplicateCopy) -> Bool {
        hasPictureWinner && copy.pixelCount >= maxPixels
    }

    /// Seconds this copy runs longer (+) or shorter (−) than the kept copy, when that is a minute or more.
    func durationDelta(_ copy: DuplicateCopy) -> Double? {
        guard let reference = referenceDuration, let duration = copy.durationSeconds, copy.id != keeperID else { return nil }
        let delta = duration - reference
        return abs(delta) >= 60 ? delta : nil
    }

    static func fraction(_ value: Double, of best: Double) -> Double? {
        guard best > 0, value > 0 else { return nil }
        return min(1, value / best)
    }
}

extension Array where Element == DuplicateCopy {
    /// Keeper first, then copies that need a look, then removals; otherwise the order given.
    var displayOrdered: [DuplicateCopy] {
        enumerated()
            .sorted { lhs, rhs in
                lhs.element.decision.rank != rhs.element.decision.rank
                    ? lhs.element.decision.rank < rhs.element.decision.rank
                    : lhs.offset < rhs.offset
            }
            .map(\.element)
    }

    /// Copies that could go to the holding folder (everything that is not the keeper).
    var movable: [DuplicateCopy] { filter { $0.decision != .keep } }

    var needsLook: Bool { contains { $0.decision == .check } }

    /// "3 copies · keeping the 4K HDR10 copy" (card) or "3 copies · keeping 4K HDR10" (row).
    func summary(short: Bool) -> String {
        let count = DCFormat.copies(self.count)
        guard let keeper = first(where: { $0.decision == .keep }) else {
            return "\(count) \u{00B7} none marked to keep"
        }
        guard let quality = keeper.qualitySummary else {
            return "\(count) \u{00B7} keeping the best copy"
        }
        return short ? "\(count) \u{00B7} keeping \(quality)" : "\(count) \u{00B7} keeping the \(quality) copy"
    }
}

extension Set where Element == String {
    /// Only the ids that belong to `copies`. Views animate on this, not on the whole set, so a
    /// change in one group does not animate every other card or row that shares the set.
    func restricted(to copies: [DuplicateCopy]) -> Set<String> {
        intersection(copies.lazy.map(\.id))
    }
}

extension Binding where Value == Set<String> {
    /// A Bool binding that is on when `id` is in the set.
    func membership(of id: String) -> Binding<Bool> {
        Binding<Bool>(
            get: { self.wrappedValue.contains(id) },
            set: { isOn in
                if isOn { self.wrappedValue.insert(id) } else { self.wrappedValue.remove(id) }
            }
        )
    }
}
