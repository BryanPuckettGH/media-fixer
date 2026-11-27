import Foundation

// MARK: - PosterItem

/// One movie or TV show on a ``PosterWall``.
///
/// A plain value type, so the app can build one from its own model:
///
/// ```swift
/// PosterItem(id: movie.folderPath,
///            title: movie.title,
///            year: movie.year,
///            posterFile: movie.folder.appendingPathComponent("poster.jpg"),
///            badges: [PosterBadge("4K"), PosterBadge("HDR"), PosterBadge("DUPLICATE")],
///            subtitle: "Harry Potter collection")
/// ```
public struct PosterItem: Identifiable, Hashable, Sendable {
    /// Whether the item is a film or a series. Only changes the icon on the generated placeholder.
    public enum Kind: String, Hashable, Sendable, CaseIterable {
        case movie
        case show
    }

    /// Stable identity used for selection and diffing (for example the folder path).
    /// Must be unique within a section.
    public var id: String
    /// Display title, e.g. "Harry Potter and the Chamber of Secrets".
    public var title: String
    /// Release year shown next to the title; `nil` hides it.
    public var year: Int?
    /// Local artwork, usually `poster.jpg` in the movie folder. It may be missing, slow
    /// (network drives) or unreadable: the card shows a generated placeholder straight away and
    /// cross-fades to the real poster once a thumbnail is ready (off the main thread).
    public var posterFile: URL?
    /// Small labels on the artwork. Picture/sound labels (`.neutral`, `.quality`, `.premium`) sit at
    /// the top of the poster; outcome labels (`.success`, `.warning`, `.critical`) sit at the bottom.
    public var badges: [PosterBadge]
    /// Optional second line, e.g. "Harry Potter collection".
    public var subtitle: String?
    /// Film or series; picks the placeholder icon (film strip or TV).
    public var kind: Kind

    public init(
        id: String,
        title: String,
        year: Int? = nil,
        posterFile: URL? = nil,
        badges: [PosterBadge] = [],
        subtitle: String? = nil,
        kind: Kind = .movie
    ) {
        self.id = id
        self.title = title
        self.year = year
        self.posterFile = posterFile
        self.badges = badges
        self.subtitle = subtitle
        self.kind = kind
    }
}

// MARK: - PosterBadge

/// A small label drawn on a poster, such as "4K", "HDR", "DUPLICATE" or "NEW NAME".
///
/// Leave `tone` out and it is picked from the text: resolutions are `.quality`, HDR/Dolby Vision/
/// Atmos `.premium`, "DUPLICATE"/"REVIEW" `.warning`, "NEW NAME"/"KEEP" `.success`, "JUNK"/"REMOVE"
/// `.critical`, anything else `.neutral`.
///
/// Picture and sound badges appear on nearly every poster, so they are drawn quietly (light lettering
/// on dark glass). Colour is saved for outcomes, so the posters that need attention stand out.
public struct PosterBadge: Hashable, Sendable {
    /// Semantic colour of a badge.
    public enum Tone: String, Hashable, Sendable, CaseIterable {
        /// Dimmed white on dark glass. Plain facts ("EXTRAS", "SUBS", "TV").
        case neutral
        /// White on dark glass. Resolution ("4K", "1080p", "720p").
        case quality
        /// Gold on dark glass. Premium picture or sound ("HDR", "DOLBY VISION", "ATMOS").
        case premium
        /// Green with a checkmark. A good outcome ("NEW NAME", "KEEP").
        case success
        /// Orange with a warning triangle. Needs a look ("DUPLICATE", "REVIEW").
        case warning
        /// Red with an ✕. Broken or going away ("JUNK", "REMOVE").
        case critical
    }

    /// Text shown on the badge. Short, upper-case labels look best.
    public var text: String
    /// Colour of the badge.
    public var tone: Tone
    /// Optional SF Symbol drawn before the text, e.g. "sparkles". When `nil`, outcome tones
    /// (`.success`, `.warning`, `.critical`) show their standard status glyph, so the meaning never
    /// depends on colour alone; picture tones show text only.
    public var systemImage: String?

    /// - Parameters:
    ///   - text: Label, e.g. "4K".
    ///   - tone: Colour; `nil` (the default) picks one from the text.
    ///   - systemImage: Optional SF Symbol name shown before the text.
    public init(_ text: String, tone: Tone? = nil, systemImage: String? = nil) {
        self.text = text
        self.tone = tone ?? Tone.inferred(from: text)
        self.systemImage = systemImage
    }
}

public extension PosterBadge {
    static let fourK = PosterBadge("4K", tone: .quality)
    static let fullHD = PosterBadge("1080p", tone: .quality)
    static let hd = PosterBadge("720p", tone: .quality)
    static let hdr = PosterBadge("HDR", tone: .premium)
    static let dolbyVision = PosterBadge("DOLBY VISION", tone: .premium)
    static let duplicate = PosterBadge("DUPLICATE", tone: .warning)
    static let newName = PosterBadge("NEW NAME", tone: .success)
    static let junk = PosterBadge("JUNK", tone: .critical)
}

extension PosterBadge.Tone {
    /// Outcome tones are drawn at the bottom of the poster, picture tones at the top.
    var isOutcome: Bool {
        switch self {
        case .success, .warning, .critical: return true
        case .neutral, .quality, .premium: return false
        }
    }

    static func inferred(from text: String) -> Self {
        let upper = text.uppercased()
        let words = Set(
            upper.split(whereSeparator: { !($0.isLetter || $0.isNumber || $0 == "+") }).map(String.init)
        )
        func has(_ candidates: [String]) -> Bool {
            candidates.contains { candidate in
                candidate.contains(" ") ? upper.contains(candidate) : words.contains(candidate)
            }
        }
        if has(["JUNK", "REMOVE", "DELETE", "SAMPLE", "BROKEN", "CORRUPT", "UNREADABLE", "TRASH", "ERROR"]) {
            return .critical
        }
        if has(["DUPLICATE", "DUPLICATES", "DUPE", "DUP", "REVIEW", "CHECK", "CONFLICT", "UNMATCHED", "UNKNOWN"]) {
            return .warning
        }
        if has(["NEW NAME", "RENAME", "RENAMED", "KEEP", "KEEPER", "BEST", "FIXED", "MATCHED", "TIDY", "NEW", "OK"]) {
            return .success
        }
        if has(["HDR", "HDR10", "HDR10+", "DOLBY", "DV", "ATMOS", "IMAX", "REMUX", "HLG"]) {
            return .premium
        }
        let resolutionPrefixes = ["4320", "2160", "1440", "1080", "720", "576", "540", "480"]
        if has(["4K", "8K", "UHD", "QHD", "FHD", "HD", "SD"])
            || words.contains(where: { word in resolutionPrefixes.contains(where: { word.hasPrefix($0) }) }) {
            return .quality
        }
        return .neutral
    }
}

// MARK: - PosterSection

/// A titled group of posters, e.g. every film in the "Harry Potter" collection.
/// A section without a title draws no header (useful for "everything else"); a section without
/// items is not drawn at all.
public struct PosterSection: Identifiable, Hashable, Sendable {
    /// Stable identity of the section; keep it unique within a wall (for example the collection name).
    public var id: String
    /// Header text, e.g. "Harry Potter". `nil` draws no header.
    public var title: String?
    /// Secondary header line, e.g. "Collection · 8 films".
    public var subtitle: String?
    /// Optional SF Symbol shown before the title, e.g. "rectangle.stack.fill".
    public var systemImage: String?
    /// Posters in display order.
    public var items: [PosterItem]

    /// - Parameter id: Defaults to the title (or "untitled").
    public init(
        id: String? = nil,
        title: String? = nil,
        subtitle: String? = nil,
        systemImage: String? = nil,
        items: [PosterItem]
    ) {
        self.id = id ?? title ?? "untitled"
        self.title = title
        self.subtitle = subtitle
        self.systemImage = systemImage
        self.items = items
    }
}

// MARK: - Caption style

/// Where a ``PosterWall`` shows titles.
public enum PosterCaptionStyle: Hashable, Sendable {
    /// Title and year under every poster: best for scanning a big library. Titles get two lines;
    /// a longer one ends in "…" and its tooltip shows it in full. Hovering lifts the poster.
    case below
    /// A clean wall of artwork: the title is revealed on the poster when it is hovered or selected.
    case onHover
}
