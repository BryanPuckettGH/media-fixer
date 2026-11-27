import SwiftUI

/// A Finder-like tree of a library *after* tidying, with what changed on every line.
///
/// - Folders open and close (Option-click opens or closes everything inside).
/// - Each changed item shows its new name, with "was <old name>" underneath and a
///   coloured pill: green new, blue renamed, orange moved. Closed folders show coloured
///   dots counting the changes inside.
/// - Removed items are listed in their own "Going to the holding folder" group, each with
///   its reason first.
/// - The header has a summary, search (matches are marked and keep their folders
///   visible; Esc clears it), "Only show changes", and Expand All / Collapse All.
///
/// The tree is built once and shown as a flat, lazy list, so 20,000+ changes stay smooth.
/// Build the `changes` array once (in your model), not inside `body`: the view rebuilds its
/// tree whenever the array it is given changes.
///
/// ```swift
/// TreeDiffView(changes: plan.map { op in
///     TreeDiffChange(id: op.id, before: op.src, after: op.dst, kind: op.kind, note: op.reason)
/// }, options: TreeDiffOptions(library: .movies, initialExpansion: .depth(1)))
/// ```
public struct TreeDiffView: View {
    private let changes: [TreeDiffChange]
    private let options: TreeDiffOptions
    @StateObject private var model: TreeDiffModel
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.treeDiffStaticRendering) private var isStatic

    public init(changes: [TreeDiffChange], options: TreeDiffOptions = TreeDiffOptions()) {
        self.changes = changes
        self.options = options
        _model = StateObject(wrappedValue: TreeDiffModel(changes: changes, options: options))
    }

    public var body: some View {
        let palette = TreeDiffPalette(colorScheme)
        ScrollViewReader { proxy in
            VStack(alignment: .leading, spacing: 16) {
                if options.showsHeader {
                    TreeDiffHeader(model: model, options: options, palette: palette, isStatic: isStatic) {
                        model.revealHolding()
                        DispatchQueue.main.async {
                            withAnimation(.easeInOut(duration: 0.35)) {
                                proxy.scrollTo(TreeDiffRow.holdingHeaderID, anchor: .top)
                            }
                        }
                    }
                }
                card(palette: palette)
            }
        }
        .onChange(of: changes) { _, newValue in
            model.rebuild(changes: newValue)
        }
    }

    // MARK: Card

    @ViewBuilder
    private func card(palette: TreeDiffPalette) -> some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        Group {
            if model.rows.isEmpty {
                TreeDiffEmptyState(model: model, palette: palette)
                    .frame(maxWidth: .infinity, minHeight: 200, maxHeight: isStatic ? nil : .infinity)
            } else if isStatic {
                VStack(spacing: 0) { rowViews(palette: palette) }
                    .padding(.vertical, 6)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) { rowViews(palette: palette) }
                        .padding(.vertical, 6)
                }
                .scrollContentBackground(.hidden)
            }
        }
        .background(shape.fill(palette.card))
        .clipShape(shape)
        .overlay(shape.strokeBorder(palette.cardStroke, lineWidth: 1))
        .shadow(color: palette.cardShadow, radius: palette.isDark ? 0 : 10, x: 0, y: palette.isDark ? 0 : 3)
    }

    private func rowViews(palette: TreeDiffPalette) -> some View {
        let words = model.highlightWords
        return ForEach(model.rows) { row in
            rowView(row, words: words, palette: palette)
        }
    }

    @ViewBuilder
    private func rowView(_ row: TreeDiffRow, words: [String], palette: TreeDiffPalette) -> some View {
        switch row.content {
        case .node(let i):
            let node = model.tree.nodes[i]
            TreeDiffNodeRow(node: node,
                            index: i,
                            depth: row.depth,
                            isExpanded: row.isExpanded,
                            isContext: row.isContext,
                            countText: TreeDiffText.folderCount(node, library: options.library),
                            highlight: words,
                            palette: palette,
                            generation: model.generation,
                            toggle: { [model] index, recursive in
                                if recursive || isStatic {
                                    model.toggle(index, recursive: recursive)
                                } else {
                                    withAnimation(.easeOut(duration: 0.16)) { model.toggle(index) }
                                }
                            })
                .equatable()
        case .holdingHeader:
            TreeDiffHoldingHeaderRow(title: options.holdingFolderTitle,
                                     subtitle: options.holdingFolderSubtitle,
                                     count: model.visibleRemovedCount,
                                     isExpanded: row.isExpanded,
                                     palette: palette,
                                     toggle: { [model] in
                                         withAnimation(.easeOut(duration: 0.16)) { model.toggleHolding() }
                                     })
        case .removed(let j):
            TreeDiffRemovedRow(item: model.tree.removed[j], index: j, highlight: words,
                               palette: palette, generation: model.generation)
                .equatable()
        }
    }
}

// MARK: - Empty states

/// What the card shows when there are no rows: no search matches, nothing to change,
/// or nothing at all. Each offers the one action that gets the list back.
struct TreeDiffEmptyState: View {
    @ObservedObject var model: TreeDiffModel
    let palette: TreeDiffPalette

    var body: some View {
        VStack(spacing: 0) {
            if model.isSearching {
                content(symbol: "magnifyingglass",
                        tint: nil,
                        title: "No names match “\(model.searchText.trimmingCharacters(in: .whitespaces))”",
                        message: "Check the spelling, or try fewer words.",
                        action: ("Clear Search", { model.searchText = "" }))
            } else if model.onlyChanges {
                content(symbol: "checkmark.circle",
                        tint: palette.ink(.create),
                        title: "Nothing to change",
                        message: "Everything here is already tidy.",
                        action: ("Show Everything", { model.onlyChanges = false }))
            } else {
                content(symbol: "folder",
                        tint: nil,
                        title: "Nothing to show yet",
                        message: "The plan for this library will appear here.",
                        action: nil)
            }
        }
        .multilineTextAlignment(.center)
        .padding(32)
    }

    @ViewBuilder
    private func content(symbol: String, tint: Color?, title: String, message: String,
                         action: (String, () -> Void)?) -> some View {
        Image(systemName: symbol)
            .font(.system(size: 28, weight: .light))
            .foregroundStyle(tint.map { AnyShapeStyle($0) } ?? AnyShapeStyle(.tertiary))
            .padding(.bottom, 12)
        Text(title)
            .font(.system(size: 15, weight: .semibold))
            .lineLimit(2)
            .padding(.bottom, 4)
        Text(message)
            .font(.system(size: 12))
            .foregroundStyle(.secondary)
        if let action {
            Button(action: action.1) {
                Text(action.0)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.accentInk)
                    .padding(.horizontal, 12)
                    .frame(height: 24)
                    .background(Capsule(style: .continuous).fill(palette.wash(.rename)))
                    .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .padding(.top, 16)
        }
    }
}

// MARK: - Header

struct TreeDiffHeader: View {
    @ObservedObject var model: TreeDiffModel
    let options: TreeDiffOptions
    let palette: TreeDiffPalette
    let isStatic: Bool
    let showHolding: () -> Void

    var body: some View {
        let totals = model.tree.totals
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(options.title)
                    .font(.system(size: 20, weight: .semibold))
                Text(subtitle(totals))
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
            }
            chips(totals)
            // Full labels when there is room; icon-only Expand / Collapse when narrow.
            ViewThatFits(in: .horizontal) {
                controls(compact: false)
                controls(compact: true)
            }
        }
    }

    private func controls(compact: Bool) -> some View {
        HStack(spacing: 8) {
            TreeDiffSearchField(text: $model.searchText, palette: palette, isStatic: isStatic)
                .frame(minWidth: compact ? 140 : 200, idealWidth: 260, maxWidth: 260)
                .layoutPriority(1)
            TreeDiffSwitch(title: "Only show changes", isOn: model.onlyChanges, palette: palette) {
                model.onlyChanges.toggle()
            }
            .fixedSize()
            Spacer(minLength: 8)
            if model.hasExpandableFolders {
                HStack(spacing: 4) {
                    TreeDiffToolbarButton(title: "Expand All", symbol: "arrow.up.and.line.horizontal.and.arrow.down",
                                          showsTitle: !compact, palette: palette) {
                        model.expandAll()
                    }
                    TreeDiffToolbarButton(title: "Collapse All", symbol: "arrow.down.and.line.horizontal.and.arrow.up",
                                          showsTitle: !compact, palette: palette) {
                        model.collapseAll()
                    }
                }
                .fixedSize()
            }
        }
    }

    private func subtitle(_ t: TreeDiffTotals) -> String {
        let noun: (Int) -> String = { n in
            switch options.library {
            case .movies: return n == 1 ? "1 movie" : "\(n.formatted()) movies"
            case .tvShows: return n == 1 ? "1 episode" : "\(n.formatted()) episodes"
            }
        }
        var parts = [noun(t.videos)]
        parts.append(t.folders == 1 ? "1 folder" : "\(t.folders.formatted()) folders")
        if t.changed == 0 {
            parts.append("nothing to change")
        } else {
            parts.append(t.changed == 1 ? "1 change" : "\(t.changed.formatted()) changes")
        }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder
    private func chips(_ t: TreeDiffTotals) -> some View {
        if t.changed > 0 {
            HStack(spacing: 8) {
                TreeDiffChip(kind: .create, count: t.created, label: "new", palette: palette)
                TreeDiffChip(kind: .rename, count: t.renamed, label: "renamed", palette: palette)
                TreeDiffChip(kind: .move, count: t.moved, label: "moved", palette: palette)
                if t.removed > 0 {
                    Button(action: showHolding) {
                        TreeDiffChip(kind: .remove, count: t.removed, label: "to the holding folder", palette: palette,
                                     showsArrow: true)
                    }
                    .buttonStyle(.plain)
                    .help("Show the items going to the holding folder")
                }
            }
        }
    }
}

struct TreeDiffChip: View {
    let kind: TreeDiffChange.Kind
    let count: Int
    let label: String
    let palette: TreeDiffPalette
    var showsArrow = false

    var body: some View {
        if count > 0 {
            HStack(spacing: 6) {
                TreeDiffKindDot(kind: kind, palette: palette, size: 8)
                Text("\(Text(count.formatted()).font(.system(size: 12, weight: .semibold).monospacedDigit()).foregroundStyle(palette.ink(kind))) \(label)")
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                if showsArrow {
                    Image(systemName: "chevron.right")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundStyle(palette.ink(kind).opacity(0.8))
                }
            }
            .padding(.horizontal, 12)
            .frame(height: 24)
            .background(Capsule(style: .continuous).fill(palette.wash(kind)))
            .contentShape(Capsule())
            .fixedSize()
        }
    }
}

struct TreeDiffSearchField: View {
    @Binding var text: String
    let palette: TreeDiffPalette
    let isStatic: Bool

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(.secondary)
            ZStack(alignment: .leading) {
                if text.isEmpty {
                    Text("Search names")
                        .foregroundStyle(.tertiary)
                        .allowsHitTesting(false)
                }
                if isStatic {
                    Text(text)
                } else {
                    TextField("", text: $text)
                        .textFieldStyle(.plain)
                        .accessibilityLabel("Search names")
                        .onExitCommand { text = "" }
                }
            }
            .font(.system(size: 13))
            .lineLimit(1)
            .frame(maxWidth: .infinity, alignment: .leading)
            if !text.isEmpty {
                Button {
                    text = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 12))
                        .foregroundStyle(.tertiary)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Clear search")
            }
        }
        .padding(.horizontal, 8)
        .frame(height: 28)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(palette.field))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(palette.fieldStroke, lineWidth: 1))
    }
}

/// A small switch drawn with shapes (so it also shows up in rendered previews).
struct TreeDiffSwitch: View {
    let title: String
    let isOn: Bool
    let palette: TreeDiffPalette
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                ZStack(alignment: isOn ? .trailing : .leading) {
                    Capsule(style: .continuous)
                        .fill(isOn ? palette.accent : palette.switchOff)
                        .frame(width: 28, height: 16)
                    Circle()
                        .fill(Color.white)
                        .frame(width: 13, height: 13)
                        .shadow(color: .black.opacity(0.18), radius: 1, x: 0, y: 0.5)
                        .padding(.horizontal, 1.5)
                }
                .animation(.snappy(duration: 0.18), value: isOn)
                Text(title)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(.primary)
                    .lineLimit(1)
            }
            .padding(.horizontal, 8)
            .frame(height: 28)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(isOn ? palette.wash(.rename) : palette.field))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(title)
        .accessibilityValue(isOn ? "On" : "Off")
    }
}

struct TreeDiffToolbarButton: View {
    let title: String
    let symbol: String
    var showsTitle = true
    let palette: TreeDiffPalette
    let action: () -> Void
    @State private var isHovered = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 6) {
                Image(systemName: symbol)
                    .font(.system(size: 11, weight: .semibold))
                if showsTitle {
                    Text(title)
                        .font(.system(size: 12, weight: .medium))
                        .lineLimit(1)
                }
            }
            .foregroundStyle(.secondary)
            .padding(.horizontal, 8)
            .frame(minWidth: 28)
            .frame(height: 28)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(isHovered ? palette.hover : Color.clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .help(title)
        .accessibilityLabel(title)
    }
}

// MARK: - Static rendering (for previews and screenshots)

private struct TreeDiffStaticRenderingKey: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    var treeDiffStaticRendering: Bool {
        get { self[TreeDiffStaticRenderingKey.self] }
        set { self[TreeDiffStaticRenderingKey.self] = newValue }
    }
}

@_spi(TreeDiffSnapshot)
extension View {
    /// Lays the tree out without a scroll view or text field, so `ImageRenderer` can draw
    /// every row. For screenshots and previews only.
    public func treeDiffStaticRendering(_ enabled: Bool = true) -> some View {
        environment(\.treeDiffStaticRendering, enabled)
    }
}
