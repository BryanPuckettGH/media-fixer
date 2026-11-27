import AppKit
import SwiftUI

/// Row geometry. Everything sits on a 4-pt grid, rows on an 8-pt grid (32 pt for one line,
/// about 40 pt for two). One level of indent is exactly chevron + gap + half an icon, so a
/// child's chevron sits right under the centre of its parent's folder icon.
enum TreeDiffMetrics {
    static let leading: CGFloat = 12
    static let trailing: CGFloat = 16
    static let chevron: CGFloat = 16
    static let chevronGap: CGFloat = 2
    static let icon: CGFloat = 20
    static let iconGap: CGFloat = 8
    static let indent: CGFloat = 20
    static let pillColumn: CGFloat = 80
    static let columnGap: CGFloat = 12
    static let rowHeight: CGFloat = 32
    static let rowInset: CGFloat = 6
    static let rowRadius: CGFloat = 7

    /// Where the name starts, measured from the row's leading edge, at depth 0.
    static var textStart: CGFloat { leading + chevron + chevronGap + icon + iconGap }
}

// MARK: - Small pieces

struct TreeDiffKindDot: View {
    let kind: TreeDiffChange.Kind
    let palette: TreeDiffPalette
    var size: CGFloat = 7

    var body: some View {
        Circle()
            .fill(palette.dot(kind))
            .frame(width: size, height: size)
            .overlay(Circle().strokeBorder(Color.white.opacity(palette.isDark ? 0.12 : 0.35), lineWidth: 0.5))
    }
}

/// "Renamed", "Moved", "New": the hue says it, so no extra dot inside.
struct TreeDiffKindPill: View {
    let kind: TreeDiffChange.Kind
    let palette: TreeDiffPalette

    var body: some View {
        Text(kind.pillLabel)
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(palette.ink(kind))
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(Capsule(style: .continuous).fill(palette.wash(kind)))
            .fixedSize()
    }
}

/// Faint vertical lines that show which folder a row belongs to. They hang from each
/// ancestor's chevron.
struct TreeDiffGuides: View {
    let depth: Int
    let palette: TreeDiffPalette

    var body: some View {
        if depth > 0 {
            Canvas { ctx, size in
                for level in 0..<depth {
                    let x = TreeDiffMetrics.leading + CGFloat(level) * TreeDiffMetrics.indent + TreeDiffMetrics.chevron / 2
                    ctx.fill(Path(CGRect(x: x.rounded() - 0.5, y: 0, width: 1, height: size.height)), with: .color(palette.guide))
                }
            }
            .allowsHitTesting(false)
        }
    }
}

struct TreeDiffChevron: View {
    let isExpanded: Bool
    var body: some View {
        Image(systemName: "chevron.right")
            .font(.system(size: 10, weight: .bold))
            .foregroundStyle(.secondary)
            .rotationEffect(.degrees(isExpanded ? 90 : 0))
            .frame(width: TreeDiffMetrics.chevron, height: TreeDiffMetrics.chevron)
            .contentShape(Rectangle())
    }
}

struct TreeDiffIcon: View {
    let type: TreeDiffFileType
    let palette: TreeDiffPalette
    var muted = false

    var body: some View {
        Image(systemName: type.symbol)
            .font(.system(size: type == .folder ? 14 : 13, weight: .regular))
            .symbolRenderingMode(.hierarchical)
            .foregroundStyle(muted ? AnyShapeStyle(.tertiary) : AnyShapeStyle(palette.icon(type)))
            .frame(width: TreeDiffMetrics.icon, height: 16)
    }
}

/// Little "● 3  ● 1" summary of what changes inside a closed folder.
struct TreeDiffInsideSummary: View {
    let node: TreeDiffNode
    let palette: TreeDiffPalette

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            item(.create, node.newInside)
            item(.rename, node.renamedInside)
            item(.move, node.movedInside)
        }
        .font(.system(size: 11, weight: .medium).monospacedDigit())
        .foregroundStyle(.secondary)
        .help(TreeDiffText.insideSummary(node))
    }

    @ViewBuilder
    private func item(_ kind: TreeDiffChange.Kind, _ count: Int) -> some View {
        if count > 0 {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                TreeDiffKindDot(kind: kind, palette: palette, size: 6)
                    .alignmentGuide(.firstTextBaseline) { d in d[VerticalAlignment.center] + 4 }
                Text(count.formatted())
            }
        }
    }
}

enum TreeDiffText {
    static func folderCount(_ n: TreeDiffNode, library: TreeDiffOptions.Library) -> String? {
        guard n.isFolder else { return nil }
        if n.videoCount == 0 {
            if n.fileCount == 0 { return n.children.isEmpty ? "Empty" : nil }
            return n.fileCount == 1 ? "1 file" : "\(n.fileCount.formatted()) files"
        }
        switch library {
        case .movies:
            if n.videoCount == 1 && n.videoFolderChildren == 0 { return nil }
            return n.videoCount == 1 ? "1 movie" : "\(n.videoCount.formatted()) movies"
        case .tvShows:
            let eps = n.videoCount == 1 ? "1 episode" : "\(n.videoCount.formatted()) episodes"
            if n.videoFolderChildren > 1 { return "\(n.videoFolderChildren) seasons · \(eps)" }
            return eps
        }
    }

    static func location(_ relative: String) -> String {
        relative.isEmpty ? "the top level" : relative.replacingOccurrences(of: "/", with: " › ")
    }

    /// "3 new, 1 renamed and 2 moved inside" (tooltip and VoiceOver for the dots).
    static func insideSummary(_ n: TreeDiffNode) -> String {
        var parts: [String] = []
        if n.newInside > 0 { parts.append("\(n.newInside.formatted()) new") }
        if n.renamedInside > 0 { parts.append("\(n.renamedInside.formatted()) renamed") }
        if n.movedInside > 0 { parts.append("\(n.movedInside.formatted()) moved") }
        guard let last = parts.popLast() else { return "" }
        return (parts.isEmpty ? last : parts.joined(separator: ", ") + " and " + last) + " inside"
    }

    static func tooltip(_ n: TreeDiffNode) -> String {
        var lines: [String] = []
        switch n.kind {
        case .create: lines.append(n.isFolder ? "New folder" : "New file")
        case .rename: lines.append("Renamed")
        case .move: lines.append("Moved")
        case .remove: lines.append("Going to the holding folder")
        case .unchanged: lines.append("Stays as it is")
        }
        if let was = n.wasName { lines.append("Was: \(was)") }
        if let from = n.movedFrom { lines.append("Moved from: \(location(from))") }
        lines.append("After: \(n.path)")
        if let note = n.note, !note.isEmpty { lines.append(note) }
        return lines.joined(separator: "\n")
    }

    /// `text` with the search matches marked, or plain text when not searching.
    static func highlighted(_ text: String, _ words: [String], _ palette: TreeDiffPalette) -> Text {
        guard !words.isEmpty else { return Text(text) }
        let ranges = TreeDiffPaths.matchRanges(in: text, words: words)
        guard !ranges.isEmpty else { return Text(text) }
        var attributed = AttributedString(text)
        for r in ranges {
            guard let lo = AttributedString.Index(r.lowerBound, within: attributed),
                  let hi = AttributedString.Index(r.upperBound, within: attributed) else { continue }
            attributed[lo..<hi][AttributeScopes.SwiftUIAttributes.BackgroundColorAttribute.self] = palette.highlight
        }
        return Text(attributed)
    }
}

// MARK: - Rows

/// One file or folder of the tree. Accessories (chevron, icon, counts, pill) sit on the
/// first line's baseline, like Mail and Xcode, so a two-line row still reads as one name.
struct TreeDiffNodeRow: View, Equatable {
    let node: TreeDiffNode
    let index: Int
    let depth: Int
    let isExpanded: Bool
    let isContext: Bool
    let countText: String?
    let highlight: [String]
    let palette: TreeDiffPalette
    let generation: Int
    let toggle: (_ index: Int, _ recursive: Bool) -> Void

    @State private var isHovered = false

    nonisolated static func == (a: TreeDiffNodeRow, b: TreeDiffNodeRow) -> Bool {
        a.index == b.index && a.depth == b.depth && a.isExpanded == b.isExpanded && a.isContext == b.isContext
            && a.palette == b.palette && a.generation == b.generation && a.countText == b.countText
            && a.highlight == b.highlight
    }

    private var changed: Bool { node.kind != .unchanged }

    var body: some View {
        let detail = detailText
        HStack(alignment: .firstTextBaseline, spacing: 0) {
            TreeDiffChevron(isExpanded: isExpanded)
                .opacity(node.isFolder ? 1 : 0)
                .alignmentGuide(.firstTextBaseline) { d in d[VerticalAlignment.center] + 4 }
            TreeDiffIcon(type: node.fileType, palette: palette, muted: isContext && !changed)
                .alignmentGuide(.firstTextBaseline) { d in d[VerticalAlignment.center] + 4 }
                .padding(.leading, TreeDiffMetrics.chevronGap)
                .padding(.trailing, TreeDiffMetrics.iconGap)
            VStack(alignment: .leading, spacing: 1) {
                TreeDiffText.highlighted(node.name, highlight, palette)
                    .font(.system(size: 13, weight: changed ? .medium : .regular))
                    .foregroundStyle(isContext ? AnyShapeStyle(.secondary) : AnyShapeStyle(.primary))
                    .lineLimit(1)
                    .truncationMode(.middle)
                if let detail {
                    detail
                        .font(.system(size: 11))
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            .padding(.vertical, 5)
            Spacer(minLength: TreeDiffMetrics.columnGap)
            if node.isFolder && !isExpanded && node.hasChangesInside {
                TreeDiffInsideSummary(node: node, palette: palette)
                    .padding(.trailing, TreeDiffMetrics.columnGap)
            }
            if let countText {
                Text(countText)
                    .font(.system(size: 12).monospacedDigit())
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .fixedSize()
                    .padding(.trailing, TreeDiffMetrics.columnGap)
            }
            Group {
                if changed {
                    TreeDiffKindPill(kind: node.kind, palette: palette)
                } else {
                    Text(" ").font(.system(size: 11)).hidden()
                }
            }
            .frame(width: TreeDiffMetrics.pillColumn, alignment: .trailing)
        }
        .padding(.leading, TreeDiffMetrics.leading + CGFloat(depth) * TreeDiffMetrics.indent)
        .padding(.trailing, TreeDiffMetrics.trailing)
        .frame(minHeight: TreeDiffMetrics.rowHeight)
        .background(alignment: .leading) { TreeDiffGuides(depth: depth, palette: palette) }
        .background {
            RoundedRectangle(cornerRadius: TreeDiffMetrics.rowRadius, style: .continuous)
                .fill(isHovered ? palette.hover : Color.clear)
                .padding(.horizontal, TreeDiffMetrics.rowInset)
        }
        .contentShape(Rectangle())
        .onHover { isHovered = $0 }
        .onTapGesture {
            guard node.isFolder else { return }
            let recursive = NSEvent.modifierFlags.contains(.option)
            toggle(index, recursive)
        }
        .help(TreeDiffText.tooltip(node))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityLabel)
        .accessibilityAddTraits(node.isFolder ? .isButton : [])
        .accessibilityHint(node.isFolder ? (isExpanded ? "Closes the folder" : "Opens the folder") : "")
    }

    /// "was: <old name> in <old folder>  ·  <reason>". Values in grey, the little
    /// connecting words a step quieter. A new item needs no "New folder" line: its pill says so.
    private var detailText: Text? {
        let quiet = palette.muted
        var parts: [Text] = []
        if let was = node.wasName {
            let old = TreeDiffText.highlighted(was, highlight, palette).foregroundStyle(.secondary)
            // A folder that moved out of the top level (into a collection, say) needs no
            // "in the top level": the Moved pill and its new place already say it.
            if let from = node.movedFrom, !(node.isFolder && from.isEmpty) {
                let place = Text(TreeDiffText.location(from)).foregroundStyle(.secondary)
                parts.append(Text("\(Text("was").foregroundStyle(quiet)) \(old) \(Text("in").foregroundStyle(quiet)) \(place)"))
            } else {
                parts.append(Text("\(Text("was").foregroundStyle(quiet)) \(old)"))
            }
        } else if let from = node.movedFrom {
            let place = Text(TreeDiffText.location(from)).foregroundStyle(.secondary)
            parts.append(Text("\(Text("moved from").foregroundStyle(quiet)) \(place)"))
        }
        if let note = node.note, !note.isEmpty {
            parts.append(TreeDiffText.highlighted(note, highlight, palette).foregroundStyle(.secondary))
        }
        guard var text = parts.first else { return nil }
        for p in parts.dropFirst() {
            text = Text("\(text)\(Text("  ·  ").foregroundStyle(quiet))\(p)")
        }
        return text
    }

    private var accessibilityLabel: String {
        var s = "\(node.name), \(node.fileType.spokenName)"
        if let countText { s += ", \(countText)" }
        if changed { s += ", \(node.kind.pillLabel)" }
        if let was = node.wasName { s += ", was \(was)" }
        if let from = node.movedFrom { s += ", moved from \(TreeDiffText.location(from))" }
        if let note = node.note { s += ", \(note)" }
        if node.isFolder, !isExpanded, node.hasChangesInside { s += ", \(TreeDiffText.insideSummary(node))" }
        return s
    }
}

/// Header of the "Going to the holding folder" group: a quiet neutral band, the archive
/// box is the only red. Its title lines up with the top-level names above it.
struct TreeDiffHoldingHeaderRow: View {
    let title: String
    let subtitle: String
    let count: Int
    let isExpanded: Bool
    let palette: TreeDiffPalette
    let toggle: () -> Void
    @State private var isHovered = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 0) {
            TreeDiffChevron(isExpanded: isExpanded)
                .alignmentGuide(.firstTextBaseline) { d in d[VerticalAlignment.center] + 4 }
            ZStack {
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(palette.wash(.remove))
                Image(systemName: "archivebox.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(palette.ink(.remove))
            }
            .frame(width: TreeDiffMetrics.icon, height: TreeDiffMetrics.icon)
            .alignmentGuide(.firstTextBaseline) { d in d[VerticalAlignment.center] + 4 }
            .padding(.leading, TreeDiffMetrics.chevronGap)
            .padding(.trailing, TreeDiffMetrics.iconGap)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
                    .lineLimit(1)
                Text(subtitle)
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: TreeDiffMetrics.columnGap)
            Text(count == 1 ? "1 item" : "\(count.formatted()) items")
                .font(.system(size: 12).monospacedDigit())
                .foregroundStyle(.secondary)
                .fixedSize()
                .padding(.trailing, TreeDiffMetrics.columnGap)
            Text(" ").font(.system(size: 11)).hidden()
                .frame(width: TreeDiffMetrics.pillColumn)
        }
        .padding(.leading, TreeDiffMetrics.leading)
        .padding(.trailing, TreeDiffMetrics.trailing)
        .padding(.vertical, 8)
        .background {
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(isHovered ? palette.hover : palette.groupWash)
                .padding(.horizontal, TreeDiffMetrics.rowInset)
        }
        .contentShape(Rectangle())
        .onHover { isHovered = $0 }
        .onTapGesture(perform: toggle)
        .padding(.top, 8)
        .padding(.bottom, 4)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(title), \(count) items. \(subtitle)")
        .accessibilityAddTraits(.isButton)
        .accessibilityAddTraits(.isHeader)
        .accessibilityHint(isExpanded ? "Hides the list" : "Shows the list")
    }
}

/// An item going to the holding folder. The reason comes first ("Duplicate: keeping the
/// sharper 1080p copy"), because that is what makes it safe to say yes.
struct TreeDiffRemovedRow: View, Equatable {
    let item: TreeDiffRemovedItem
    let index: Int
    let highlight: [String]
    let palette: TreeDiffPalette
    let generation: Int
    @State private var isHovered = false

    nonisolated static func == (a: TreeDiffRemovedRow, b: TreeDiffRemovedRow) -> Bool {
        a.index == b.index && a.palette == b.palette && a.generation == b.generation && a.highlight == b.highlight
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 0) {
            TreeDiffIcon(type: item.fileType, palette: palette, muted: true)
                .alignmentGuide(.firstTextBaseline) { d in d[VerticalAlignment.center] + 4 }
                .padding(.leading, TreeDiffMetrics.chevronGap)
                .padding(.trailing, TreeDiffMetrics.iconGap)
            VStack(alignment: .leading, spacing: 1) {
                TreeDiffText.highlighted(item.name, highlight, palette)
                    .font(.system(size: 13))
                    .strikethrough(true, color: palette.strike)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
                detail
                    .font(.system(size: 11))
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            .padding(.vertical, 5)
            Spacer(minLength: TreeDiffMetrics.columnGap)
        }
        .padding(.leading, TreeDiffMetrics.leading + TreeDiffMetrics.indent + TreeDiffMetrics.chevron)
        .padding(.trailing, TreeDiffMetrics.trailing)
        .frame(minHeight: TreeDiffMetrics.rowHeight)
        .background {
            RoundedRectangle(cornerRadius: TreeDiffMetrics.rowRadius, style: .continuous)
                .fill(isHovered ? palette.hover : Color.clear)
                .padding(.horizontal, TreeDiffMetrics.rowInset)
        }
        .contentShape(Rectangle())
        .onHover { isHovered = $0 }
        .help("Going to the holding folder\nFrom: \(item.path)" + (item.note.map { "\n\($0)" } ?? ""))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(item.name), going to the holding folder" + (item.note.map { ", \($0)" } ?? "")
                            + ", from \(TreeDiffText.location(item.location))")
    }

    private var detail: Text {
        let quiet = palette.muted
        let from = Text("\(Text("from").foregroundStyle(quiet)) \(Text(TreeDiffText.location(item.location)).foregroundStyle(.secondary))")
        guard let note = item.note, !note.isEmpty else { return from }
        let reason = TreeDiffText.highlighted(note, highlight, palette).foregroundStyle(.secondary)
        return Text("\(reason)\(Text("  ·  ").foregroundStyle(quiet))\(from)")
    }
}
