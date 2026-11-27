import AppKit
import SwiftUI

/// An adaptive, scrolling wall of 2:3 movie or TV posters, optionally grouped into sections
/// (for example one section per collection, like "Harry Potter").
///
/// - Artwork loads asynchronously off the main thread (ImageIO thumbnails, shared `NSCache`);
///   a poster that scrolls away stops loading. Missing or slow files show a generated placeholder.
/// - Hovering lifts a poster. With `.onHover` captions it also reveals the title on the artwork;
///   with `.below` the caption already shows it, and the tooltip has any title that was cut short.
/// - Clicking selects (⌘-click toggles, ⇧-click selects a range, clicking empty space clears),
///   double-clicking calls `onOpen`, right-clicking shows `contextMenu`.
///
/// ```swift
/// @State private var selection: Set<String> = []
///
/// PosterWall(sections: sections, selection: $selection, onOpen: { item in reveal(item) }) { item in
///     Button("Show in Finder") { reveal(item) }
///     Button("Keep This Copy") { keep(item) }
/// }
/// ```
public struct PosterWall<MenuContent: View>: View {
    private let sections: [PosterSection]
    private let selection: Binding<Set<String>>?
    private let minimumPosterWidth: CGFloat
    private let captions: PosterCaptionStyle
    private let onOpen: ((PosterItem) -> Void)?
    private let menu: ((PosterItem) -> MenuContent)?

    // Snapshot knobs (see `_snapshot(hovering:)`).
    var embedsInScrollView = true
    var forcedHoverIDs: Set<String> = []

    @State private var anchorID: String?
    @State private var cursorID: String?
    @State private var gridWidth: CGFloat = 0
    @FocusState private var isFocused: Bool

    /// - Parameters:
    ///   - sections: Groups of posters, drawn in order. Sections without a title draw no header.
    ///   - selection: IDs of selected items. `nil` turns selection off.
    ///   - minimumPosterWidth: Smallest poster width in points; columns grow to fill the width.
    ///   - captions: Where titles appear (`.below` by default).
    ///   - onOpen: Called on double-click (and the accessibility "Open" action).
    ///   - contextMenu: Right-click menu for the clicked item.
    public init(
        sections: [PosterSection],
        selection: Binding<Set<String>>? = nil,
        minimumPosterWidth: CGFloat = 150,
        captions: PosterCaptionStyle = .below,
        onOpen: ((PosterItem) -> Void)? = nil,
        @ViewBuilder contextMenu: @escaping (PosterItem) -> MenuContent
    ) {
        self.sections = sections
        self.selection = selection
        self.minimumPosterWidth = minimumPosterWidth
        self.captions = captions
        self.onOpen = onOpen
        self.menu = contextMenu
    }

    /// A wall without section headers.
    public init(
        items: [PosterItem],
        selection: Binding<Set<String>>? = nil,
        minimumPosterWidth: CGFloat = 150,
        captions: PosterCaptionStyle = .below,
        onOpen: ((PosterItem) -> Void)? = nil,
        @ViewBuilder contextMenu: @escaping (PosterItem) -> MenuContent
    ) {
        self.init(
            sections: [PosterSection(items: items)],
            selection: selection,
            minimumPosterWidth: minimumPosterWidth,
            captions: captions,
            onOpen: onOpen,
            contextMenu: contextMenu
        )
    }

    public var body: some View {
        if sections.allSatisfy({ $0.items.isEmpty }) {
            ContentUnavailableView(
                "No Titles",
                systemImage: "film.stack",
                description: Text("Movies and shows will appear here.")
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if embedsInScrollView {
            ScrollViewReader { proxy in
                ScrollView(.vertical) { grid(scrollProxy: proxy) }
            }
        } else {
            grid(scrollProxy: nil)
        }
    }

    // MARK: Grid

    private var columns: [GridItem] {
        [GridItem(
            .adaptive(minimum: minimumPosterWidth, maximum: minimumPosterWidth * 1.45),
            spacing: PosterMetrics.columnSpacing,
            alignment: .top
        )]
    }

    /// Sections to draw, keyed by their own `id` (not their position, so inserting or removing a
    /// section doesn't hand one section's views and animations to another). Empty sections are
    /// skipped; a repeated `id` gets a suffix so `ForEach` stays unique.
    private var visibleSections: [(key: String, section: PosterSection)] {
        var seen: [String: Int] = [:]
        return sections.filter { !$0.items.isEmpty }.map { section in
            let repeats = seen[section.id, default: 0]
            seen[section.id] = repeats + 1
            return (repeats == 0 ? section.id : "\(section.id)#\(repeats)", section)
        }
    }

    private func grid(scrollProxy: ScrollViewProxy?) -> some View {
        let visible = visibleSections
        return LazyVGrid(columns: columns, alignment: .leading, spacing: PosterMetrics.rowSpacing) {
            ForEach(visible, id: \.key) { entry in
                Section {
                    ForEach(entry.section.items) { item in
                        cell(for: item)
                    }
                } header: {
                    if entry.section.title != nil {
                        PosterSectionHeader(section: entry.section, isFirst: entry.key == visible.first?.key)
                    }
                }
            }
        }
        .background {
            // Measures the grid so arrow keys know how many columns there are.
            GeometryReader { proxy in
                Color.clear
                    .onAppear { gridWidth = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, width in gridWidth = width }
            }
        }
        .padding(.horizontal, PosterMetrics.horizontalInset)
        .padding(.top, PosterMetrics.topInset)
        .padding(.bottom, PosterMetrics.bottomInset)
        .background {
            // Clicking empty space clears the selection, like Finder.
            Color.clear
                .contentShape(Rectangle())
                .onTapGesture { selection?.wrappedValue = [] }
        }
        .focusable(selection != nil || onOpen != nil)
        .focusEffectDisabled()
        .focused($isFocused)
        .onKeyPress(keys: [.leftArrow, .rightArrow, .upArrow, .downArrow]) { press in
            moveCursor(press.key, extending: press.modifiers.contains(.shift), scrollProxy: scrollProxy)
        }
        .onKeyPress(.return) { openCursorItem() }
        .onKeyPress(.escape) {
            guard let selection, !selection.wrappedValue.isEmpty else { return .ignored }
            selection.wrappedValue = []
            return .handled
        }
    }

    @ViewBuilder
    private func cell(for item: PosterItem) -> some View {
        let card = PosterCard(
            item: item,
            isSelected: selection?.wrappedValue.contains(item.id) ?? false,
            forceHover: forcedHoverIDs.contains(item.id),
            captions: captions
        )
        .equatable()
        .id(item.id)
        .contentShape(Rectangle())
        .gesture(TapGesture(count: 2).onEnded { onOpen?(item) })
        .simultaneousGesture(TapGesture().onEnded { click(item) })
        .accessibilityAction { click(item) }
        .accessibilityAction(named: Text("Open")) { onOpen?(item) }

        if let menu {
            card.contextMenu { menu(item) }
        } else {
            card
        }
    }

    // MARK: Selection

    private func click(_ item: PosterItem) {
        isFocused = true
        cursorID = item.id
        guard let selection else { return }
        let flags = NSEvent.modifierFlags
        var selected = selection.wrappedValue
        if flags.contains(.command) {
            if selected.contains(item.id) { selected.remove(item.id) } else { selected.insert(item.id) }
            anchorID = item.id
        } else if flags.contains(.shift), let anchorID,
                  let range = rangeOfIDs(from: anchorID, to: item.id) {
            selected.formUnion(range)
        } else {
            selected = [item.id]
            anchorID = item.id
        }
        selection.wrappedValue = selected
    }

    // MARK: Keyboard

    /// Columns LazyVGrid's adaptive layout fits into the measured width.
    private var columnCount: Int {
        let slot = minimumPosterWidth + PosterMetrics.columnSpacing
        return max(1, Int((gridWidth + PosterMetrics.columnSpacing) / slot))
    }

    /// Arrow keys move through the grid in reading order, row by row, crossing section boundaries
    /// the way the eye does (sections always start a new row). Shift extends the selection.
    private func moveCursor(_ key: KeyEquivalent, extending: Bool, scrollProxy: ScrollViewProxy?) -> KeyPress.Result {
        guard let selection else { return .ignored }
        let rows = sections.map { $0.items.map(\.id) }.filter { !$0.isEmpty }
        guard let firstID = rows.first?.first else { return .ignored }

        let current = cursorID.flatMap { id in selection.wrappedValue.contains(id) ? id : nil }
            ?? rows.joined().first(where: selection.wrappedValue.contains)
        var target = firstID
        if let current, let s = rows.firstIndex(where: { $0.contains(current) }),
           let i = rows[s].firstIndex(of: current) {
            let columns = columnCount
            let column = i % columns
            var (ns, ni) = (s, i)
            switch key {
            case .leftArrow:
                if i > 0 { ni = i - 1 } else if s > 0 { ns = s - 1; ni = rows[ns].count - 1 }
            case .rightArrow:
                if i < rows[s].count - 1 { ni = i + 1 } else if s < rows.count - 1 { ns = s + 1; ni = 0 }
            case .downArrow:
                if i + columns < rows[s].count {
                    ni = i + columns
                } else if i / columns < (rows[s].count - 1) / columns {
                    ni = rows[s].count - 1 // short last row
                } else if s < rows.count - 1 {
                    ns = s + 1
                    ni = min(column, rows[ns].count - 1)
                }
            case .upArrow:
                if i >= columns {
                    ni = i - columns
                } else if s > 0 {
                    ns = s - 1
                    let count = rows[ns].count
                    ni = min((count - 1) / columns * columns + column, count - 1)
                }
            default:
                return .ignored
            }
            target = rows[ns][ni]
        }

        if extending {
            selection.wrappedValue.insert(target)
        } else {
            selection.wrappedValue = [target]
            anchorID = target
        }
        cursorID = target
        if let scrollProxy {
            withAnimation(.easeOut(duration: 0.2)) { scrollProxy.scrollTo(target) }
        }
        return .handled
    }

    private func openCursorItem() -> KeyPress.Result {
        guard let onOpen else { return .ignored }
        let selected = selection?.wrappedValue ?? []
        let all = sections.flatMap(\.items)
        let item = all.first(where: { $0.id == cursorID && selected.contains($0.id) })
            ?? all.first(where: { selected.contains($0.id) })
        guard let item else { return .ignored }
        onOpen(item)
        return .handled
    }

    private func rangeOfIDs(from start: String, to end: String) -> [String]? {
        let order = sections.flatMap { $0.items.map(\.id) }
        guard let a = order.firstIndex(of: start), let b = order.firstIndex(of: end) else { return nil }
        return Array(order[min(a, b)...max(a, b)])
    }
}

public extension PosterWall where MenuContent == EmptyView {
    /// A wall of sections without a context menu.
    init(
        sections: [PosterSection],
        selection: Binding<Set<String>>? = nil,
        minimumPosterWidth: CGFloat = 150,
        captions: PosterCaptionStyle = .below,
        onOpen: ((PosterItem) -> Void)? = nil
    ) {
        self.sections = sections
        self.selection = selection
        self.minimumPosterWidth = minimumPosterWidth
        self.captions = captions
        self.onOpen = onOpen
        self.menu = nil
    }

    /// A wall without section headers or a context menu.
    init(
        items: [PosterItem],
        selection: Binding<Set<String>>? = nil,
        minimumPosterWidth: CGFloat = 150,
        captions: PosterCaptionStyle = .below,
        onOpen: ((PosterItem) -> Void)? = nil
    ) {
        self.init(
            sections: [PosterSection(items: items)],
            selection: selection,
            minimumPosterWidth: minimumPosterWidth,
            captions: captions,
            onOpen: onOpen
        )
    }
}

extension PosterWall {
    /// For still snapshots (ImageRenderer cannot draw a ScrollView or run `.task`): lays the wall
    /// out without its scroll view and draws the given items as if the pointer were over them.
    /// Preload artwork with ``PosterThumbnailCache/preload(_:)`` first so posters appear.
    @_spi(Snapshot)
    public func _snapshot(hovering hoveredIDs: Set<String> = []) -> PosterWall {
        var copy = self
        copy.embedsInScrollView = false
        copy.forcedHoverIDs = hoveredIDs
        return copy
    }
}
