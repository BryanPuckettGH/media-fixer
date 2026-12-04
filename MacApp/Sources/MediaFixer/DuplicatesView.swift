import PlexFixerKit
import SwiftUI

struct DuplicatesView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex
    @State private var sel: Set<String> = []
    @State private var anchor: String?

    var body: some View {
        let rows = index.duplicates.filter { SearchKey.matches($0.searchKey, query: model.search) }
        let clear = rows.filter { !$0.needsLook }
        let look = rows.filter(\.needsLook)
        // The order the copies appear on screen (clear-cut section first), so ↑/↓ and ⇧-click follow what is shown.
        let order = (clear + look).flatMap { $0.copies.map(\.path) }
        if index.duplicates.isEmpty {
            EmptyStateView(symbol: "checkmark.circle", title: String(localized: "No duplicate movies"),
                           message: String(localized: "Every movie is in your library only once. Nice!"))
        } else if rows.isEmpty {
            EmptyStateView(symbol: "magnifyingglass", title: String(localized: "No matches"), message: String(localized: "No duplicate matches “\(model.search)”."))
        } else {
            VStack(spacing: 0) {
            actionBar
            Divider()
            ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14, pinnedViews: [.sectionHeaders]) {
                    if !clear.isEmpty {
                        Section {
                            ForEach(clear) { DuplicateCard(row: $0, order: order, sel: $sel, anchor: $anchor) }
                        } header: {
                            header(String(localized: "Safe to remove"), count: clear.count,
                                   subtitle: String(localized: "Safe to clean up. Uncheck a copy to keep it anyway."))
                        }
                    }
                    if !look.isEmpty {
                        Section {
                            ForEach(look) { DuplicateCard(row: $0, order: order, sel: $sel, anchor: $anchor) }
                        } header: {
                            header(String(localized: "Needs a look"), count: look.count,
                                   subtitle: String(localized: "Media Fixer was not completely sure, so these are never removed automatically. Compare them yourself."))
                        }
                    }
                }
                .padding(18)
            }
            // Keep the row the arrow keys moved to on screen (scrolls the least it can).
            .onChange(of: anchor) { _, new in
                if let new { withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(new) } }
            }
            }
            }
        }
    }

    private var actionBar: some View {
        let n = model.duplicateCopiesToRemove(index)
        return HStack(spacing: 12) {
            Text(n == 1 ? "1 duplicate copy will go to the holding folder. Click rows to select; double-click shows them in Finder."
                 : n > 0 ? "\(n.formatted()) duplicate copies will go to the holding folder. Click rows to select; double-click shows them in Finder."
                       : "Nothing here is removed automatically. Click rows to select; double-click shows them in Finder.")
                .font(.callout).foregroundStyle(.secondary)
            Spacer()
            Button { model.requestFix(.duplicates) } label: { Label("Remove Duplicates…", systemImage: "square.on.square.dashed") }
                .buttonStyle(.borderedProminent)
                .disabled(model.readiness(for: .duplicates) != .ok)
                .help(model.readiness(for: .duplicates) == .ok ? String(localized: "Move only the duplicate copies to the holding folder") : model.readinessHelp(model.readiness(for: .duplicates)))
        }
        .padding(.horizontal, 16).padding(.vertical, 8)
    }

    private func header(_ title: String, count: Int, subtitle: String) -> some View {
        SectionTitle(title: title, count: count, subtitle: subtitle)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 8)
            .background(.bar)
    }
}

private struct DuplicateCard: View {
    @Environment(AppModel.self) private var model
    let row: DuplicateRow
    let order: [String]
    @Binding var sel: Set<String>
    @Binding var anchor: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text(row.displayTitle).font(.title3.weight(.semibold))
                if row.kind == "possible" { Pill(text: String(localized: "maybe the same movie"), color: .orange) }
                else if row.needsLook { Pill(text: String(localized: "needs a look"), color: .orange) }
                Spacer()
                if row.reclaimBytes > 0 {
                    Text("Frees \(Format.bytes(row.reclaimBytes))")
                        .font(.callout.weight(.medium))
                        .foregroundStyle(.green)
                }
            }
            if !row.notes.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(row.notes, id: \.self) { note in
                        Label(note, systemImage: "info.circle").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            VStack(spacing: 8) {
                ForEach(row.copies) { copy in
                    CopyLine(copy: copy, groupNeedsLook: row.needsLook)
                        .selectableCard(id: copy.path, order: order, selection: $sel, anchor: $anchor,
                                        onSpace: copy.removable ? { toggleKept(copy) } : nil)
                        .id(copy.path)
                }
            }
        }
        .cardBackground()
    }

    /// Space on a selected copy ticks or unticks its box, like clicking it.
    private func toggleKept(_ copy: CopyRow) {
        if model.selections.keptCopies.contains(copy.id) {
            model.selections.keptCopies.remove(copy.id)
        } else {
            model.selections.keptCopies.insert(copy.id)
        }
    }
}

private struct CopyLine: View {
    @Environment(AppModel.self) private var model
    let copy: CopyRow
    let groupNeedsLook: Bool
    @State private var hovering = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            // The same leading column on every row: the box (or a greyed "kept" box), then the badge,
            // sitting on one baseline.
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                if copy.removable {
                    IncludeToggle(isOn: includeBinding,
                                  help: String(localized: "Checked: this copy goes to the holding folder. Uncheck it to keep the copy."),
                                  label: String(localized: "Move \(fileName) to the holding folder"))
                } else {
                    Toggle(isOn: .constant(false)) { Text(copy.action == "keep" ? "\(fileName) is kept" : "\(fileName) is not removed automatically") }
                        .toggleStyle(.checkbox)
                        .labelsHidden()
                        .disabled(true)
                        .help(copy.action == "keep" ? "This is the copy that is kept." : "Media Fixer never removes this copy by itself.")
                }
                ActionBadge(action: badgeAction)
            }
            .frame(width: 96, alignment: .leading)
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 8) {
                    Pill(text: copy.resolution, color: resolutionColor(copy.resolution), filled: true)
                    if let d = copy.dimensions { Text(d).font(.callout.monospacedDigit()) }
                    if let hdr = copy.hdr { Pill(text: hdr, color: .purple) }
                    if !copy.readable { Pill(text: String(localized: "can't be read"), color: .red) }
                    Spacer()
                    Text(Format.bytes(copy.sizeBytes)).font(.callout.weight(.semibold).monospacedDigit())
                }
                HStack(spacing: 14) {
                    if let b = copy.bitrate { Fact(symbol: "speedometer", text: b) }
                    if let c = copy.codec { Fact(symbol: "cpu", text: c) }
                    if let d = copy.duration { Fact(symbol: "clock", text: d) }
                }
                PathText(path: copy.path, font: .callout)
                Text(reasonText)
                    .font(.callout)
                    .foregroundStyle(copy.action == "keep" ? .green : (copy.action == "remove" ? .primary : .orange))
            }
            // VoiceOver reads the details as one line; the checkbox stays its own control.
            .accessibilityElement(children: .combine)
        }
        .padding(10)
        .background(rowTint, in: RoundedRectangle(cornerRadius: 10))
        .onHover { hovering = $0 }
        .removedStyle(copy.path, model: model)
    }

    private var kept: Bool { model.selections.keptCopies.contains(copy.id) }

    private var fileName: String { (copy.path as NSString).lastPathComponent }

    private var badgeAction: String {
        if copy.action == "remove" && kept { return "keep" }
        if copy.action == "remove" && !copy.removable { return "review" }
        return copy.action
    }

    private var reasonText: String {
        if copy.action == "remove" && kept { return String(localized: "You chose to keep this copy.") }
        if copy.action == "remove" && !copy.removable {
            return String(localized: "\(copy.reason) (not removed automatically; have a look)")
        }
        return copy.reason.isEmpty ? (copy.action == "keep" ? String(localized: "The copy that is kept") : "") : copy.reason.prefix(1).uppercased() + copy.reason.dropFirst()
    }

    private var rowTint: Color {
        switch badgeAction {
        case "keep": return Color.green.opacity(hovering ? 0.10 : 0.06)
        case "remove": return Color.red.opacity(hovering ? 0.10 : 0.06)
        default: return Color.orange.opacity(hovering ? 0.10 : 0.06)
        }
    }

    private var includeBinding: Binding<Bool> {
        Binding(get: { !model.selections.keptCopies.contains(copy.id) },
                set: { on in
                    if on { model.selections.keptCopies.remove(copy.id) } else { model.selections.keptCopies.insert(copy.id) }
                })
    }
}
