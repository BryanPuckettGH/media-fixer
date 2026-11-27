import SwiftUI

/// A side-by-side comparison of every copy of one movie or episode.
///
/// Shows a header (poster, title, year, how much space the approved moves free), then one tile
/// per copy: a big resolution pill, HDR badge, bars for picture / bitrate / size scaled to the
/// best copy, running time, codec, file path, the KEEP / REMOVE / CHECK decision with its
/// plain-English reason, and a "Move to holding folder" switch for every copy that is not kept.
/// Copies sit side by side when there is room and stack as full-width rows when the card is
/// narrow (`ViewThatFits`). The kept copy is always shown first.
///
/// The card draws its own rounded background, so place it straight in a `ScrollView`.
///
/// ```swift
/// @State private var approved = DuplicateCopy.suggestedIncluded(group.copies)
///
/// DuplicateCompareCard(
///     title: "Harry Potter and the Chamber of Secrets",
///     year: 2002,
///     copies: group.copies,
///     included: $approved,
///     onReveal: { path in
///         NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
///     })
/// ```
public struct DuplicateCompareCard: View {
    private let title: String
    private let year: Int?
    private let copies: [DuplicateCopy]
    @Binding private var included: Set<String>
    private let poster: Image?
    private let onReveal: ((String) -> Void)?

    @Environment(\.colorScheme) private var scheme

    /// - Parameters:
    ///   - title: Movie or episode title, for example "Harry Potter and the Chamber of Secrets".
    ///   - year: Release year, or `nil` to leave it out.
    ///   - copies: Every copy in the group, in any order (the kept copy is shown first).
    ///   - included: Ids of the copies the user approves moving to the holding folder. The
    ///     switches read and write this set; ids of kept copies are ignored.
    ///     `DuplicateCopy.suggestedIncluded(_:)` gives a good starting value.
    ///   - poster: Optional poster artwork. Without one the card shows a gradient with initials.
    ///   - onReveal: Called with a copy's `path` when the user clicks "Show in Finder".
    ///     Pass `nil` to hide those buttons.
    public init(
        title: String,
        year: Int? = nil,
        copies: [DuplicateCopy],
        included: Binding<Set<String>>,
        poster: Image? = nil,
        onReveal: ((String) -> Void)? = nil
    ) {
        self.title = title
        self.year = year
        self.copies = copies
        self._included = included
        self.poster = poster
        self.onReveal = onReveal
    }

    public var body: some View {
        let ordered = copies.displayOrdered
        let metrics = GroupMetrics(ordered)
        let palette = DCPalette(scheme)
        let reasons = ordered.map(\.reason)

        VStack(alignment: .leading, spacing: 18) {
            CardHeader(title: title, year: year, copies: ordered, included: included, poster: poster)

            ViewThatFits(in: .horizontal) {
                // Side by side: every column gets the same height so the switches line up.
                HStack(alignment: .top, spacing: 12) {
                    ForEach(ordered) { copy in
                        tile(for: copy, metrics: metrics, arrangement: .column, reasons: reasons)
                            .frame(minWidth: 200, idealWidth: 236, maxWidth: .infinity)
                    }
                }
                .fixedSize(horizontal: false, vertical: true)

                // Narrow: one full-width row per copy.
                VStack(spacing: 10) {
                    ForEach(ordered) { copy in
                        tile(for: copy, metrics: metrics, arrangement: .row, reasons: [])
                    }
                }
            }

            if !ordered.movable.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: "arrow.uturn.backward.circle")
                    Text("Nothing is deleted. Moved copies wait in the holding folder, and you can undo the clean-up.")
                        .fixedSize(horizontal: false, vertical: true)
                }
                .font(.caption)
                .foregroundStyle(.secondary)
            }
        }
        .padding(20)
        .background(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .fill(palette.card)
                .shadow(color: palette.shadow, radius: 16, x: 0, y: 6)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .strokeBorder(palette.stroke, lineWidth: 1)
        )
        .animation(.snappy(duration: 0.2), value: included)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Text(year.map { "\(title), \(String($0)). Duplicates." } ?? "\(title). Duplicates."))
    }

    private func tile(for copy: DuplicateCopy, metrics: GroupMetrics, arrangement: CopyTile.Arrangement, reasons: [String]) -> CopyTile {
        CopyTile(
            copy: copy,
            metrics: metrics,
            arrangement: arrangement,
            reasonSizers: reasons,
            isIncluded: $included.membership(of: copy.id),
            onReveal: onReveal)
    }
}

// MARK: - Header

private struct CardHeader: View {
    let title: String
    let year: Int?
    let copies: [DuplicateCopy]
    let included: Set<String>
    let poster: Image?

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .center, spacing: 14) {
                posterView
                titleBlock
                    .frame(minWidth: 0, idealWidth: 240, maxWidth: .infinity, alignment: .leading)
                SavingsBadge(copies: copies, included: included)
            }
            // Very narrow: the savings badge moves under the title.
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .center, spacing: 14) {
                    posterView
                    titleBlock
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                SavingsBadge(copies: copies, included: included, alignment: .leading)
            }
        }
    }

    private var posterView: some View {
        PosterThumb(title: title, poster: poster)
            .frame(width: 46, height: 68)
    }

    private var titleBlock: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(title)
                    .font(.title2.weight(.bold))
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                if let year {
                    Text(verbatim: String(year))
                        .font(.title3)
                        .foregroundStyle(.secondary)
                        .fixedSize()
                }
            }
            if copies.needsLook {
                // Badge beside the subtitle when it fits, underneath it when it does not.
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        subtitleText
                        NeedsLookBadge()
                    }
                    VStack(alignment: .leading, spacing: 5) {
                        subtitleText
                        NeedsLookBadge()
                    }
                }
            } else {
                subtitleText
            }
        }
    }

    private var subtitleText: some View {
        Text(subtitle)
            .font(.subheadline)
            .foregroundStyle(.secondary)
            .lineLimit(1)
    }

    private var subtitle: String {
        let count = DCFormat.copies(copies.count)
        guard let keeper = copies.first(where: { $0.decision == .keep }) else { return count }
        let quality = [keeper.resolutionLabel, keeper.hdr].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
        return "\(count) \u{00B7} keeping the \(quality) copy"
    }
}

/// "Frees 17.3 GB" capsule with a one-line explanation underneath.
private struct SavingsBadge: View {
    let copies: [DuplicateCopy]
    let included: Set<String>
    var alignment: HorizontalAlignment = .trailing

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let movable = copies.movable
        let moving = movable.filter { included.contains($0.id) }
        let freed = DuplicateCopy.bytesFreed(copies, included: included)
        let potential = movable.reduce(Int64(0)) { $0 + max(0, $1.sizeBytes) }
        let tint = DuplicateCopy.Decision.keep.tint(scheme)
        let active = freed > 0

        VStack(alignment: alignment, spacing: 4) {
            HStack(spacing: 6) {
                Image(systemName: active ? "sparkles" : "internaldrive")
                    .font(.system(size: 13, weight: .semibold))
                Text(active ? "Frees \(DCFormat.bytes(freed))" : "Nothing to move yet")
                    .font(.system(size: 15, weight: .bold, design: .rounded))
                    .monospacedDigit()
            }
            .foregroundStyle(active ? tint : Color.secondary)
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(
                Capsule().fill(active ? tint.opacity(scheme == .dark ? 0.18 : 0.12) : Color.primary.opacity(0.06))
            )

            Text(caption(moving: moving.count, movable: movable.count, potential: potential))
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
        .fixedSize()
        .accessibilityElement(children: .combine)
    }

    private func caption(moving: Int, movable: Int, potential: Int64) -> String {
        if movable == 0 { return "Only one copy" }
        if moving == 0 { return "Could free \(DCFormat.bytes(potential))" }
        if moving == movable { return "\(DCFormat.copies(moving)) to the holding folder" }
        return "\(moving) of \(DCFormat.copies(movable)) to the holding folder"
    }
}
