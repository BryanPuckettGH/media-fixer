import AppKit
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
            Button("Move to Trash…", role: .destructive) { model.requestTrash(rels) }.disabled(!enabled || model.isBusy)
        }
    }
}

/// Selectable rows: double-click shows them in Finder, right-click opens the file menu,
/// and the selection is shared with the toolbar's "Show Selected in Finder".
struct FileSelectionActions<ID: Hashable>: ViewModifier {
    @Environment(AppModel.self) private var model
    let selection: Set<ID>
    let paths: (Set<ID>) -> [String]

    func body(content: Content) -> some View {
        content
            .contextMenu(forSelectionType: ID.self) { ids in
                FileMenu(rels: paths(ids))
            } primaryAction: { ids in
                model.reveal(relpaths: paths(ids))
            }
            .onChange(of: selection) { _, new in model.selectedPaths = paths(new) }
    }
}

extension View {
    func fileSelection<ID: Hashable>(_ selection: Set<ID>, paths: @escaping (Set<ID>) -> [String]) -> some View {
        modifier(FileSelectionActions(selection: selection, paths: paths))
    }

    /// For lists whose selection ids are the relative paths themselves.
    func fileSelection(_ selection: Set<String>) -> some View {
        modifier(FileSelectionActions(selection: selection, paths: { Array($0).sorted() }))
    }

    /// Greys out and strikes through an item that was moved to the Trash.
    func removedStyle(_ rel: String, model: AppModel) -> some View {
        let gone = model.isTrashed(rel)
        return self.opacity(gone ? 0.4 : 1).strikethrough(gone)
    }
}

/// A card-style row (not inside a List) that supports click, ⌘/⇧ click, double-click and the file menu.
struct SelectableCard: ViewModifier {
    @Environment(AppModel.self) private var model
    let id: String
    let order: [String]
    @Binding var selection: Set<String>
    @Binding var anchor: String?

    func body(content: Content) -> some View {
        content
            .overlay(RoundedRectangle(cornerRadius: 10)
                .stroke(Color.accentColor, lineWidth: selection.contains(id) ? 2 : 0))
            .contentShape(Rectangle())
            .onTapGesture(count: 2) {
                selection = [id]; anchor = id
                model.reveal(relpaths: [id])
            }
            .onTapGesture { click() }
            .contextMenu { FileMenu(rels: selection.contains(id) ? order.filter(selection.contains) : [id]) }
            .onChange(of: selection) { _, new in model.selectedPaths = order.filter(new.contains) }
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
    }
}

extension View {
    func selectableCard(id: String, order: [String], selection: Binding<Set<String>>, anchor: Binding<String?>) -> some View {
        modifier(SelectableCard(id: id, order: order, selection: selection, anchor: anchor))
    }
}
