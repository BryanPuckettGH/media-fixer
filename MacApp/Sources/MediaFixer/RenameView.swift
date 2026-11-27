import PlexFixerKit
import SwiftUI

struct RenameView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex
    @AppStorage("rename.onlyChanges") private var onlyChanges = true
    @State private var collapsed: Set<String> = []
    @State private var showTips = true
    @State private var sel: Set<String> = []

    var body: some View {
        let groups = filteredGroups
        VStack(spacing: 0) {
            controls
            Divider()
            if groups.isEmpty {
                if onlyChanges && model.search.isEmpty {
                    EmptyStateView(symbol: "checkmark.circle", title: "Every name is already tidy",
                                   message: "No movie folder or file needs a new name. Turn off “Only show changes” to see them all.")
                } else {
                    EmptyStateView(symbol: "magnifyingglass", title: "No matches", message: "No movie matches “\(model.search)”.")
                }
            } else {
                List(selection: $sel) {
                    if showTips { tips }
                    ForEach(groups) { g in
                        Section(isExpanded: expandedBinding(g.id)) {
                            ForEach(g.rows) { RenameRow(row: $0).tag($0.id) }
                        } header: {
                            HStack {
                                Image(systemName: g.isCollection ? "rectangle.stack.fill" : "film")
                                    .foregroundStyle(g.isCollection ? Color.purple : Color.secondary)
                                Text(g.isCollection ? g.name : "Movies not in a collection").font(.headline)
                                Text("\(g.rows.count.formatted())").foregroundStyle(.secondary)
                                if g.isCollection { Text("→ \(g.name)/").font(.caption.monospaced()).foregroundStyle(.secondary) }
                            }
                        }
                    }
                }
                .listStyle(.inset)
                .fileSelection(sel)
            }
        }
    }

    private var filteredGroups: [LayoutGroup] {
        index.layoutGroups.compactMap { g in
            let rows = g.rows.filter { (!onlyChanges || $0.changed) && SearchKey.matches($0.searchKey, query: model.search) }
            return rows.isEmpty ? nil : LayoutGroup(id: g.id, name: g.name, rows: rows)
        }
    }

    private var controls: some View {
        let changed = index.layout.filter(\.willRename)
        let left = changed.filter { model.selections.leaveAlone.contains($0.id) }.count
        let kept = index.numbers.foldersKeptAsIs
        return HStack(spacing: 14) {
            Toggle("Only show changes", isOn: $onlyChanges).toggleStyle(.switch).controlSize(.small)
            Text("\((changed.count - left).formatted()) of \(index.layout.count.formatted()) movies get new names"
                 + (left > 0 ? ", \(left.formatted()) unticked by you" : "")
                 + (kept > 0 ? ", \(kept.formatted()) keep their names on purpose" : ""))
                .font(.callout)
                .foregroundStyle(.secondary)
            Spacer()
            Button("Expand All") { collapsed = [] }.controlSize(.small)
            Button("Collapse All") { collapsed = Set(index.layoutGroups.map(\.id)) }.controlSize(.small)
            Menu("Select") {
                Button("Rename All") { model.selections.leaveAlone.subtract(changed.map(\.id)) }
                Button("Leave All As They Are") { model.selections.leaveAlone.formUnion(changed.map(\.id)) }
            }
            .controlSize(.small)
            .fixedSize()
            Button { model.requestFix(.tidy) } label: { Label("Rename Only…", systemImage: "character.cursor.ibeam") }
                .buttonStyle(.borderedProminent)
                .disabled(model.readiness(for: .tidy) != .ok)
                .help("Only renames and organizes. Nothing is moved to the holding folder.")
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }

    private var tips: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Label("Good to know", systemImage: "lightbulb").font(.callout.weight(.semibold))
                Spacer()
                Button { showTips = false } label: { Image(systemName: "xmark") }.buttonStyle(.plain).foregroundStyle(.secondary)
            }
            Text("• Collection folders (Harry Potter/…) keep Finder tidy; your media server builds its own collections.")
            Text("• Adding an {edition-…} tag makes your media server treat that movie as a new item, so its watched status may reset.")
            Text("• Your media server sees renamed movies as removed and added again; it matches them again by name and year. Posters you picked by hand may need picking again.")
            Text("• Untick a movie to keep its current names.")
        }
        .font(.callout)
        .foregroundStyle(.secondary)
        .padding(12)
        .background(Color.yellow.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
        .listRowSeparator(.hidden)
    }

    private func expandedBinding(_ id: String) -> Binding<Bool> {
        Binding(get: { !collapsed.contains(id) },
                set: { open in if open { collapsed.remove(id) } else { collapsed.insert(id) } })
    }
}

private struct RenameRow: View {
    @Environment(AppModel.self) private var model
    let row: LayoutRow

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            if row.willRename {
                IncludeToggle(isOn: includeBinding, help: "Ticked: this movie gets its new name. Untick to keep the current names.")
                    .padding(.top, 2)
            } else if row.changed {
                Image(systemName: "lock.fill").foregroundStyle(.orange).help("Keeps its names: \(row.keptAsIs ?? "")").padding(.top, 2)
            } else {
                Image(systemName: "checkmark.circle").foregroundStyle(.green).help("Already tidy").padding(.top, 2)
            }
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 8) {
                    Text(row.displayTitle).font(.body.weight(.semibold))
                    if let e = row.edition, !e.isEmpty { Pill(text: e, color: .purple) }
                    Pill(text: row.quality.rawValue, color: row.quality.color)
                    if model.selections.leaveAlone.contains(row.id) && row.willRename {
                        Pill(text: "keeps its names", color: .orange)
                    }
                    if let why = row.keptAsIs { Pill(text: "keeps its names: " + why, color: .orange) }
                }
                if row.changed {
                    BeforeAfter(before: row.currentFolder + "/", after: row.targetFolder + "/")
                    let pairs = Array(zip(row.currentVideoNames, row.targetVideoNames))
                    ForEach(pairs.indices, id: \.self) { i in
                        if pairs[i].0 != pairs[i].1 {
                            BeforeAfter(before: pairs[i].0, after: pairs[i].1).padding(.leading, 16)
                        }
                    }
                } else {
                    PathText(path: row.currentFolder + "/", font: .callout.monospaced())
                }
                ForEach(row.notes, id: \.self) { n in
                    Label(n, systemImage: "info.circle").font(.caption).foregroundStyle(.secondary)
                }
            }
        }
        .padding(.vertical, 4)
        .removedStyle(row.id, model: model)
        .opacity((row.willRename && model.selections.leaveAlone.contains(row.id)) || (row.changed && !row.willRename) ? 0.6 : 1)
    }

    private var includeBinding: Binding<Bool> {
        Binding(get: { !model.selections.leaveAlone.contains(row.id) },
                set: { on in
                    if on { model.selections.leaveAlone.remove(row.id) } else { model.selections.leaveAlone.insert(row.id) }
                })
    }
}
