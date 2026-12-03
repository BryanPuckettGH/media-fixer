import AppKit
import PlexFixerKit
import SwiftUI

/// The right-click menu for one or more files (paths are relative to the library folder).
struct FileMenu: View {
    @Environment(AppModel.self) private var model
    let rels: [String]

    var body: some View {
        if !rels.isEmpty {
            let enabled = model.canTouchFiles
            Button("Show in Finder") { model.reveal(relpaths: rels) }.disabled(!enabled)
            Button("Quick Look") { model.quickLook(relpaths: rels) }.disabled(!enabled)
            Button(rels.count > 1 ? "Copy Paths" : "Copy Path") { model.copyPaths(rels) }
            Divider()
            Button("Move to Trash…", role: .destructive) { model.requestTrash(rels) }
                .disabled(!enabled || !model.canTrash)
                .help(model.trashUnavailableReason ?? "")
        }
    }
}

/// Selectable rows: double-click shows them in Finder, right-click opens the file menu,
/// and the selection is shared with the toolbar's "Show Selected in Finder".
///
/// A List keeps rows in its selection after a search hides them. Pass `visible` (the ids of the rows
/// on screen) so the file menu, double-click and the toolbar only ever act on rows the person can see,
/// and "Move to Trash…" never includes hidden rows.
struct FileSelectionActions<ID: Hashable>: ViewModifier {
    @Environment(AppModel.self) private var model
    let selection: Set<ID>
    var visible: Set<ID>? = nil
    let paths: (Set<ID>) -> [String]

    func body(content: Content) -> some View {
        content
            .contextMenu(forSelectionType: ID.self) { ids in
                FileMenu(rels: shown(ids))
            } primaryAction: { ids in
                model.reveal(relpaths: shown(ids))
            }
            .onChange(of: selection) { _, new in model.selectedPaths = shown(new) }
            .onChange(of: visible) { _, _ in model.selectedPaths = shown(selection) }
    }

    private func shown(_ ids: Set<ID>) -> [String] {
        paths(SelectionMath.onlyVisible(ids, visible: visible))
    }
}

extension View {
    func fileSelection<ID: Hashable>(_ selection: Set<ID>, visible: Set<ID>? = nil,
                                     paths: @escaping (Set<ID>) -> [String]) -> some View {
        modifier(FileSelectionActions(selection: selection, visible: visible, paths: paths))
    }

    /// For lists whose selection ids are the relative paths themselves.
    func fileSelection(_ selection: Set<String>, visible: Set<String>? = nil) -> some View {
        modifier(FileSelectionActions(selection: selection, visible: visible, paths: { Array($0).sorted() }))
    }

    /// Greys out and strikes through an item that was moved to the Trash.
    func removedStyle(_ rel: String, model: AppModel) -> some View {
        let gone = model.isTrashed(rel)
        return self.opacity(gone ? 0.4 : 1).strikethrough(gone)
    }
}

/// A card-style row (not inside a List) that supports click, ⌘/⇧ click, double-click and the file menu.
/// It also works from the keyboard: Tab reaches it, ↑/↓ move the selection through `order`
/// (the rows on screen, in order), Return shows it in Finder and Space runs `onSpace`
/// (for example, ticking or unticking its include box).
struct SelectableCard: ViewModifier {
    @Environment(AppModel.self) private var model
    let id: String
    let order: [String]
    @Binding var selection: Set<String>
    @Binding var anchor: String?
    var onSpace: (() -> Void)? = nil
    @FocusState private var focused: Bool
    /// The card an arrow key just moved to, until that card takes the focus.
    @MainActor private static var pendingFocus: String?

    private var selected: Bool { selection.contains(id) }

    func body(content: Content) -> some View {
        keyboard(mouse(content))
            .contextMenu { FileMenu(rels: selected ? order.filter(selection.contains) : [id]) }
            .onChange(of: selection) { _, new in model.selectedPaths = order.filter(new.contains) }
            .onChange(of: order) { _, new in model.selectedPaths = new.filter(selection.contains) }
            .accessibilityAddTraits(selected ? [.isSelected] : [])
    }

    private func mouse(_ content: Content) -> some View {
        content
            .overlay(RoundedRectangle(cornerRadius: 10)
                .stroke(Color.accentColor, lineWidth: selected ? 2 : 0))
            .overlay(RoundedRectangle(cornerRadius: 10)
                .stroke(Color.accentColor.opacity(0.5), lineWidth: focused && !selected ? 2 : 0))
            .contentShape(Rectangle())
            .onTapGesture(count: 2) {
                selection = [id]; anchor = id
                model.reveal(relpaths: [id])
            }
            .onTapGesture { click() }
    }

    private func keyboard(_ view: some View) -> some View {
        view
            .focusable()
            .focusEffectDisabled()
            .focused($focused)
            .onKeyPress(keys: [.upArrow, .downArrow]) { press in
                guard let next = SelectionMath.step(order, from: id, by: press.key == .upArrow ? -1 : 1) else { return .ignored }
                Self.pendingFocus = next
                selection = [next]; anchor = next
                return .handled
            }
            .onKeyPress(.space) {
                guard let onSpace else { return .ignored }
                onSpace()
                return .handled
            }
            .onKeyPress(.return) {
                model.reveal(relpaths: selected ? order.filter(selection.contains) : [id])
                return .handled
            }
            .onChange(of: focused) { _, now in
                // Tabbing onto a card with nothing selected selects it, like a list.
                if now && selection.isEmpty { selection = [id]; anchor = id }
            }
            .onChange(of: anchor) { _, new in
                // The arrow keys move the anchor; the card it lands on takes the keyboard focus.
                if new == id && selection == [id] && !focused { focused = true; Self.pendingFocus = nil }
            }
            .onAppear {
                // In a lazy stack the next card may only be created after the scroll, too late for
                // onChange(of: anchor), so it picks up the focus the arrow key left for it here.
                if Self.pendingFocus == id && selection == [id] { focused = true; Self.pendingFocus = nil }
            }
    }

    private func click() {
        let flags = NSEvent.modifierFlags
        if flags.contains(.command) {
            if selection.contains(id) { selection.remove(id) } else { selection.insert(id) }
            anchor = id
        } else if flags.contains(.shift), let a = anchor, let i = order.firstIndex(of: a), let j = order.firstIndex(of: id) {
            selection = Set(order[min(i, j)...max(i, j)])
        } else {
            selection = [id]; anchor = id
        }
        focused = true
    }
}

extension View {
    func selectableCard(id: String, order: [String], selection: Binding<Set<String>>, anchor: Binding<String?>,
                        onSpace: (() -> Void)? = nil) -> some View {
        modifier(SelectableCard(id: id, order: order, selection: selection, anchor: anchor, onSpace: onSpace))
    }
}
