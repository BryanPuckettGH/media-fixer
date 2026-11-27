import SwiftUI

/// Colours, resolved for light or dark appearance. Plain SwiftUI colours only, so they
/// render the same in a window and in `ImageRenderer`.
///
/// Colour carries one meaning only: what happens to an item (green new, blue renamed,
/// orange moved, red going to the holding folder). File-type icons stay neutral so a pink
/// picture icon or a teal subtitle icon is never mistaken for a change.
struct TreeDiffPalette: Equatable {
    let isDark: Bool

    init(_ scheme: ColorScheme) { isDark = scheme == .dark }

    private static func hex(_ v: UInt32, _ alpha: Double = 1) -> Color {
        Color(.sRGB,
              red: Double((v >> 16) & 0xFF) / 255,
              green: Double((v >> 8) & 0xFF) / 255,
              blue: Double(v & 0xFF) / 255,
              opacity: alpha)
    }
    private func pick(_ light: UInt32, _ dark: UInt32, _ alpha: Double = 1) -> Color {
        Self.hex(isDark ? dark : light, alpha)
    }

    // MARK: Change colours (green new, blue renamed, orange moved, red removed)

    func dot(_ kind: TreeDiffChange.Kind) -> Color {
        switch kind {
        case .create: return pick(0x34C759, 0x30D158)
        case .rename: return pick(0x007AFF, 0x0A84FF)
        case .move: return pick(0xFF9500, 0xFF9F0A)
        case .remove: return pick(0xFF3B30, 0xFF453A)
        case .unchanged: return pick(0xC7C7CC, 0x48484A)
        }
    }

    /// Readable text in the same hue (darker in light mode, lighter in dark mode).
    func ink(_ kind: TreeDiffChange.Kind) -> Color {
        switch kind {
        case .create: return pick(0x1E8E3E, 0x5EDC7F)
        case .rename: return pick(0x0062CC, 0x6CB4FF)
        case .move: return pick(0xB25D00, 0xFFB648)
        case .remove: return pick(0xD0281E, 0xFF7A70)
        case .unchanged: return pick(0x6E6E73, 0x98989D)
        }
    }

    func wash(_ kind: TreeDiffChange.Kind) -> Color {
        switch kind {
        case .create: return pick(0x34C759, 0x30D158, isDark ? 0.17 : 0.13)
        case .rename: return pick(0x007AFF, 0x0A84FF, isDark ? 0.20 : 0.11)
        case .move: return pick(0xFF9500, 0xFF9F0A, isDark ? 0.18 : 0.14)
        case .remove: return pick(0xFF3B30, 0xFF453A, isDark ? 0.18 : 0.11)
        case .unchanged: return pick(0x000000, 0xFFFFFF, 0.06)
        }
    }

    // MARK: Text

    /// Small connecting words in the grey detail line ("was", "from", "·"). Quieter than
    /// `.secondary` but, unlike the system tertiary colour, still comfortably readable.
    var muted: Color { isDark ? Self.hex(0xEBEBF5, 0.42) : Self.hex(0x3C3C43, 0.48) }
    /// Line through the names of items going to the holding folder: red, but soft, because
    /// nothing is deleted.
    var strike: Color { pick(0xFF3B30, 0xFF453A, isDark ? 0.60 : 0.50) }
    /// Behind the letters that match the search (like Mail and Safari).
    var highlight: Color { isDark ? Self.hex(0xFFD60A, 0.34) : Self.hex(0xFFCC00, 0.40) }

    // MARK: Surfaces

    var card: Color { pick(0xFFFFFF, 0x1F1F22) }
    var cardStroke: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.09 : 0.08) }
    var cardShadow: Color { isDark ? Color.black.opacity(0.35) : Color.black.opacity(0.06) }
    var hover: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.06 : 0.045) }
    var guide: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.09 : 0.07) }
    var separator: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.10 : 0.08) }
    var field: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.08 : 0.05) }
    var fieldStroke: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.10 : 0.07) }
    /// Neutral band behind the holding-folder group header.
    var groupWash: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.05 : 0.035) }
    var switchOff: Color { pick(0x000000, 0xFFFFFF, isDark ? 0.22 : 0.16) }
    var accent: Color { pick(0x007AFF, 0x0A84FF) }
    var accentInk: Color { pick(0x0062CC, 0x6CB4FF) }

    // MARK: File-type icons

    /// Folders keep Finder's blue; files are neutral so colour only ever means a change.
    func icon(_ type: TreeDiffFileType) -> Color {
        switch type {
        case .folder: return pick(0x45A2F2, 0x5AAEF6)
        case .video: return pick(0x636366, 0xAEAEB2)
        case .subtitle, .artwork, .info, .text, .audio, .other: return pick(0x8E8E93, 0x8E8E93)
        }
    }
}

extension TreeDiffChange.Kind {
    /// Short label for pills and chips.
    var pillLabel: String {
        switch self {
        case .create: return "New"
        case .rename: return "Renamed"
        case .move: return "Moved"
        case .remove: return "To holding"
        case .unchanged: return "Unchanged"
        }
    }
}
