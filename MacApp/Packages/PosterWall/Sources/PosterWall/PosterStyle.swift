import SwiftUI

/// Shared measurements, so the grid, cards and headers keep one rhythm.
/// Everything sits on an 8-pt grid (4 pt for the smallest details).
enum PosterMetrics {
    static let cornerRadius: CGFloat = 8
    static let aspectRatio: CGFloat = 2.0 / 3.0
    /// Gutter between posters, across and down.
    static let columnSpacing: CGFloat = 24
    static let rowSpacing: CGFloat = 24
    /// Space between the wall and the window edges.
    static let horizontalInset: CGFloat = 24
    static let topInset: CGFloat = 16
    static let bottomInset: CGFloat = 32
    /// Distance of badges, the selection check and revealed text from the poster edge.
    static let edgeInset: CGFloat = 8
    /// Poster to caption.
    static let captionSpacing: CGFloat = 8
    static let badgeHeight: CGFloat = 16
    static let checkSize: CGFloat = 20
    static let hoverScale: CGFloat = 1.035
    static let hoverLift: CGFloat = -4
    static let ringGap: CGFloat = 2
    static let ringWidth: CGFloat = 3
}

extension Color {
    /// `Color(hex: 0x3B8CFF)`.
    init(hex: UInt32, opacity: Double = 1) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: opacity
        )
    }
}

extension PosterBadge.Tone {
    // Picture and sound facts sit on every poster, so they stay quiet: white (or gold) lettering on
    // dark glass. Colour is kept for outcomes, so an orange "DUPLICATE" stands out on a wall.
    // Every text/fill pair is at least 4.5 : 1 (WCAG AA for small text).

    /// Badge background.
    var fill: Color {
        switch self {
        case .neutral, .quality, .premium: return .black.opacity(0.62)
        case .success: return Color(hex: 0x1A7F3C)   // white text 5.1 : 1
        case .warning: return Color(hex: 0xFF9F0A)   // dark text 8.4 : 1
        case .critical: return Color(hex: 0xD70015)  // white text 5.4 : 1
        }
    }

    /// Badge lettering.
    var foreground: Color {
        switch self {
        case .neutral: return .white.opacity(0.8)
        case .quality: return .white
        case .premium: return Color(hex: 0xFFD479)
        case .success, .critical: return .white
        case .warning: return Color(hex: 0x2A1700)
        }
    }

    /// Hairline that keeps a badge's edge readable on any artwork.
    var stroke: Color {
        switch self {
        case .neutral, .quality: return .white.opacity(0.2)
        case .premium: return Color(hex: 0xFFD479, opacity: 0.35)
        case .success, .warning, .critical: return .white.opacity(0.22)
        }
    }

    /// Status glyph for outcome badges that don't name their own symbol, so the meaning never
    /// rests on colour alone.
    var defaultSymbol: String? {
        switch self {
        case .success: return "checkmark"
        case .warning: return "exclamationmark.triangle.fill"
        case .critical: return "xmark"
        case .neutral, .quality, .premium: return nil
        }
    }
}

/// Stable 64-bit FNV-1a hash. (`String.hashValue` changes every launch, so it can't pick colours.)
enum StableHash {
    static func of(_ text: String) -> UInt64 {
        var hash: UInt64 = 0xCBF2_9CE4_8422_2325
        for byte in text.lowercased().utf8 where byte != 0x20 {
            hash ^= UInt64(byte)
            hash = hash &* 0x0000_0100_0000_01B3
        }
        return hash
    }
}

/// Curated cinematic gradients for generated placeholders.
struct PosterPalette {
    let top: Color
    let bottom: Color
    let glow: Color

    private static let all: [(UInt32, UInt32, UInt32)] = [
        (0x2B4C7E, 0x0D182C, 0x76AEFF), // midnight blue
        (0x7A2E46, 0x260C17, 0xFF85A8), // wine
        (0xB0612A, 0x361708, 0xFFC27A), // amber
        (0x2F6B4F, 0x0B1F17, 0x86E6B6), // forest
        (0x4B3F9E, 0x140E36, 0xAFA3FF), // indigo
        (0x1F6F78, 0x072226, 0x74E6F2), // teal
        (0x4A5563, 0x13171D, 0xC0CCDD), // slate
        (0x6B3A7A, 0x200E28, 0xE6A8FF), // plum
        (0x8C4B32, 0x29130B, 0xFFB48E), // copper
        (0x24589C, 0x091A31, 0x82C7FF), // ocean
        (0x5E6B2F, 0x1A1F0B, 0xDCEA8F), // olive
        (0x8E2B2B, 0x2B0A0A, 0xFF8E80), // crimson
        (0x9C5B6B, 0x2C1318, 0xFFC5D2), // dusty rose
        (0x11695E, 0x041E1A, 0x63F2D4), // emerald
    ]

    static func forTitle(_ title: String) -> PosterPalette {
        let entry = all[Int(StableHash.of(title) % UInt64(all.count))]
        return PosterPalette(top: Color(hex: entry.0), bottom: Color(hex: entry.1), glow: Color(hex: entry.2))
    }
}

enum PosterText {
    private static let minorWords: Set<String> = [
        "the", "a", "an", "and", "of", "&", "le", "la", "les", "el", "los", "las", "der", "die", "das",
    ]

    /// "Harry Potter and the Philosopher's Stone" → "HP", "The Dark Knight" → "DK",
    /// "Inception" → "I", "1917" → "1917".
    static func initials(for title: String) -> String {
        let words = title
            .split(whereSeparator: { $0 == " " || $0 == ":" || $0 == "-" || $0 == "–" || $0 == "—" || $0 == "." })
            .map(String.init)
        let significant = words.filter { !minorWords.contains($0.lowercased()) }
        let candidates = significant.isEmpty ? words : significant
        guard let first = candidates.first else { return "?" }
        let firstCore = first.filter { $0.isLetter || $0.isNumber }
        if !firstCore.isEmpty, firstCore.allSatisfy(\.isNumber) {
            return String(firstCore.prefix(4))
        }
        let letters = candidates.prefix(2).compactMap { word in
            word.first(where: { $0.isLetter || $0.isNumber })
        }
        return letters.isEmpty ? "?" : String(letters).uppercased()
    }

    /// "2001 · Harry Potter collection".
    static func secondaryLine(for item: PosterItem) -> String? {
        let parts = [item.year.map(String.init), item.subtitle].compactMap { $0 }.filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// Spoken form of a badge: "DUPLICATE" → "Duplicate", "4K" stays "4K".
    static func spoken(_ badge: PosterBadge) -> String {
        let letters = badge.text.filter(\.isLetter)
        if letters.count > 3, badge.text == badge.text.uppercased() {
            return badge.text.capitalized
        }
        return badge.text
    }
}
