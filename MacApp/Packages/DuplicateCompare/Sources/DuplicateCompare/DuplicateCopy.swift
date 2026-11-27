import Foundation

/// One copy of a movie or TV episode inside a group of duplicates.
///
/// A plain value: map your own scan results into it, then hand an array of copies to
/// ``DuplicateCompareCard`` or ``DuplicateCompareRow``.
///
/// ```swift
/// DuplicateCopy(
///     id: "hp2-2160",
///     path: "/Volumes/Media/Movies/Harry Potter/Chamber of Secrets (2002)/Chamber of Secrets (2002).mkv",
///     resolutionLabel: "4K", width: 3840, height: 1600,
///     hdr: "HDR10", codec: "HEVC", bitrateMbps: 48.6,
///     sizeBytes: 58_700_000_000, durationSeconds: 9_660,
///     decision: .keep, reason: "Best picture: 4K with HDR")
/// ```
public struct DuplicateCopy: Identifiable, Hashable, Sendable {

    /// What Plex Fixer suggests doing with a copy.
    public enum Decision: String, Hashable, Sendable, CaseIterable {
        /// The best copy. It stays where it is.
        case keep
        /// A lower-quality copy. The user can approve moving it to the holding folder.
        case remove
        /// Plex Fixer is not sure (for example the running times differ), so the user decides.
        case check
    }

    /// Stable identifier. The `included` bindings of the card and the row store these ids.
    public var id: String
    /// Full path of the video file. Shown truncated in the middle, with the full path as a tooltip.
    /// This is also the value passed to `onReveal`.
    public var path: String
    /// Short quality name shown in the big pill, such as "4K", "1080p", "720p" or "SD".
    public var resolutionLabel: String
    /// Real picture width in pixels (0 when unknown).
    public var width: Int
    /// Real picture height in pixels (0 when unknown).
    public var height: Int
    /// HDR format such as "HDR10", "HDR10+", "Dolby Vision" or "HLG". `nil` for standard range.
    public var hdr: String?
    /// Video codec such as "HEVC", "H.264" or "AV1". `nil` when unknown.
    public var codec: String?
    /// Overall bitrate in megabits per second. `nil` when unknown.
    public var bitrateMbps: Double?
    /// File size in bytes.
    public var sizeBytes: Int64
    /// Running time in seconds. `nil` when unknown.
    public var durationSeconds: Double?
    /// What Plex Fixer suggests for this copy.
    public var decision: Decision
    /// Plain-English reason for the decision, for example "720p copy; a 1080p copy is kept".
    public var reason: String

    public init(
        id: String,
        path: String,
        resolutionLabel: String,
        width: Int,
        height: Int,
        hdr: String? = nil,
        codec: String? = nil,
        bitrateMbps: Double? = nil,
        sizeBytes: Int64,
        durationSeconds: Double? = nil,
        decision: Decision,
        reason: String
    ) {
        self.id = id
        self.path = path
        self.resolutionLabel = resolutionLabel
        self.width = width
        self.height = height
        self.hdr = hdr
        self.codec = codec
        self.bitrateMbps = bitrateMbps
        self.sizeBytes = sizeBytes
        self.durationSeconds = durationSeconds
        self.decision = decision
        self.reason = reason
    }
}

extension DuplicateCopy {

    /// Ids of the copies marked `.remove`: a sensible starting value for the `included` binding.
    /// Copies marked `.check` stay out until the user turns them on.
    public static func suggestedIncluded(_ copies: [DuplicateCopy]) -> Set<String> {
        Set(copies.filter { $0.decision == .remove }.map(\.id))
    }

    /// Bytes that moving the included copies to the holding folder would free.
    /// Copies marked `.keep` never count, even if their id is in `included`.
    public static func bytesFreed(_ copies: [DuplicateCopy], included: Set<String>) -> Int64 {
        copies
            .filter { $0.decision != .keep && included.contains($0.id) }
            .reduce(Int64(0)) { $0 + max(0, $1.sizeBytes) }
    }
}
