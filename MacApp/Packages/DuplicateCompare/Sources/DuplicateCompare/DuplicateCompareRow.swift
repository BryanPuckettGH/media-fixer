import SwiftUI

/// A compact one-line summary of a duplicate group, for long lists.
///
/// Shows a small poster, the title and year, one mini pill per copy (the kept copy ticked, copies
/// that will move struck through), the space the approved moves free, and a checkbox that moves
/// every copy that is not kept. The checkbox shows a dash when only some of them are approved;
/// clicking it then approves all of them.
///
/// The row draws no background, so it fits a `List`, a `LazyVStack` or your own container.
/// Open the full ``DuplicateCompareCard`` when the row is selected.
///
/// ```swift
/// List(groups, selection: $selection) { group in
///     DuplicateCompareRow(
///         title: group.title, year: group.year,
///         copies: group.copies,
///         included: $approved)          // one Set<String> can serve every group
/// }
/// ```
public struct DuplicateCompareRow: View {
    private let title: String
    private let year: Int?
    private let copies: [DuplicateCopy]
    @Binding private var included: Set<String>
    private let poster: Image?
    private let onReveal: ((String) -> Void)?

    @Environment(\.colorScheme) private var scheme

    /// - Parameters:
    ///   - title: Movie or episode title.
    ///   - year: Release year, or `nil` to leave it out.
    ///   - copies: Every copy in the group, in any order.
    ///   - included: Ids of the copies the user approves moving to the holding folder.
    ///     Ids that belong to other groups are left untouched, so one set can serve a whole list.
    ///   - poster: Optional poster artwork.
    ///   - onReveal: When set, the row's context menu offers "Show in Finder" for each copy and
    ///     calls this with the copy's `path`.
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
        let movableIDs = ordered.movable.map(\.id)
        let state = checkState(movableIDs)

        HStack(alignment: .center, spacing: 12) {
            PosterThumb(title: title, poster: poster, cornerRadius: 5)
                .frame(width: 30, height: 44)

            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(title)
                        .font(.headline)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    if let year {
                        Text(verbatim: String(year))
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .fixedSize()
                    }
                }
                HStack(spacing: 6) {
                    if ordered.needsLook {
                        NeedsLookBadge(compact: true)
                    }
                    Text(detail(ordered))
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            CopyStrip(copies: ordered, included: included)
                .fixedSize()

            RowSavings(copies: ordered, included: included)
                .frame(minWidth: 74, alignment: .trailing)

            GroupCheckbox(state: state) {
                if state == .on {
                    included.subtract(movableIDs)
                } else {
                    included.formUnion(movableIDs)
                }
            }
            .help(state == .on
                  ? "Keep every copy of \(title)"
                  : "Move the extra copies of \(title) to the holding folder")
            .accessibilityLabel(Text("Move extra copies of \(title) to the holding folder"))
            .opacity(movableIDs.isEmpty ? 0 : 1)
            .disabled(movableIDs.isEmpty)
        }
        .padding(.vertical, 8)
        .contentShape(Rectangle())
        .contextMenu {
            if let onReveal {
                ForEach(ordered) { copy in
                    Button("Show \(copy.resolutionLabel) copy in Finder") { onReveal(copy.path) }
                }
            }
        }
        .animation(.snappy(duration: 0.2), value: included)
        .accessibilityElement(children: .contain)
    }

    private func checkState(_ ids: [String]) -> GroupCheckbox.State {
        let on = ids.filter { included.contains($0) }.count
        if on == 0 { return .off }
        return on == ids.count ? .on : .mixed
    }

    private func detail(_ ordered: [DuplicateCopy]) -> String {
        if let check = ordered.first(where: { $0.decision == .check }) { return check.reason }
        let count = DCFormat.copies(ordered.count)
        guard let keeper = ordered.first(where: { $0.decision == .keep }) else { return count }
        let quality = [keeper.resolutionLabel, keeper.hdr].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
        return "\(count) \u{00B7} keeping \(quality)"
    }
}

// MARK: - Pieces

/// One mini pill per copy: ticked when kept, struck through when it will move.
private struct CopyStrip: View {
    let copies: [DuplicateCopy]
    let included: Set<String>

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        HStack(spacing: 4) {
            ForEach(copies) { copy in
                pill(copy)
            }
        }
    }

    private func pill(_ copy: DuplicateCopy) -> some View {
        let moving = copy.decision != .keep && included.contains(copy.id)
        let tint: Color = {
            switch copy.decision {
            case .keep: return DuplicateCopy.Decision.keep.tint(scheme)
            case .check: return DuplicateCopy.Decision.check.tint(scheme)
            case .remove: return moving ? DuplicateCopy.Decision.remove.tint(scheme) : Color.secondary
            }
        }()
        let symbol: String? = {
            switch copy.decision {
            case .keep: return "checkmark"
            case .check: return moving ? nil : "questionmark"
            case .remove: return nil
            }
        }()
        return HStack(spacing: 3) {
            if let symbol {
                Image(systemName: symbol)
                    .font(.system(size: 8, weight: .heavy))
            }
            Text(copy.resolutionLabel)
                .font(.system(size: 11, weight: .bold, design: .rounded))
                .strikethrough(moving, color: tint)
        }
        .foregroundStyle(tint)
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .background(Capsule().fill(tint.opacity(scheme == .dark ? 0.18 : 0.12)))
        .help(tooltip(copy, moving: moving))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text("\(copy.resolutionLabel), \(copy.decision.spokenName)\(moving ? ", moving to holding folder" : "")"))
    }

    private func tooltip(_ copy: DuplicateCopy, moving: Bool) -> String {
        var parts = [copy.resolutionLabel]
        if copy.width > 0, copy.height > 0 { parts.append(DCFormat.dimensions(width: copy.width, height: copy.height)) }
        if let hdr = copy.hdr, !hdr.isEmpty { parts.append(hdr) }
        parts.append(DCFormat.bytes(copy.sizeBytes))
        let state = moving ? "moving to the holding folder" : copy.decision.spokenName.lowercased()
        return parts.joined(separator: " \u{00B7} ") + " \u{2014} " + state + ": " + copy.reason
    }
}

/// "17.3 GB / frees" or, when nothing is approved yet, "13.9 GB / could free" in a quieter style.
private struct RowSavings: View {
    let copies: [DuplicateCopy]
    let included: Set<String>

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let freed = DuplicateCopy.bytesFreed(copies, included: included)
        let potential = copies.movable.reduce(Int64(0)) { $0 + max(0, $1.sizeBytes) }
        VStack(alignment: .trailing, spacing: 1) {
            if potential == 0 {
                Text("\u{2014}")
                    .font(.callout.weight(.semibold))
                    .foregroundStyle(.tertiary)
                Text("nothing to free")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            } else {
                Text(DCFormat.bytes(freed > 0 ? freed : potential))
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                    .monospacedDigit()
                    .foregroundStyle(freed > 0 ? DuplicateCopy.Decision.keep.tint(scheme) : Color.secondary)
                Text(freed > 0 ? "frees" : "could free")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
        .fixedSize()
        .accessibilityElement(children: .combine)
    }
}
