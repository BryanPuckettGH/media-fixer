import PlexFixerKit
import SwiftUI

struct CleanupView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex
    @State private var showSystem = false

    var body: some View {
        let groups = index.cleanupGroups.compactMap { g -> CleanupGroup? in
            let rows = g.rows.filter { SearchKey.matches($0.searchKey, query: model.search) }
            return rows.isEmpty ? nil : CleanupGroup(id: g.id, title: g.title, explanation: g.explanation, rows: rows)
        }
        if index.cleanupGroups.isEmpty {
            EmptyStateView(symbol: "sparkles", title: "Nothing to clean up",
                           message: "No junk files, sample clips or leftover folders were found.")
        } else if groups.isEmpty {
            EmptyStateView(symbol: "magnifyingglass", title: "No matches", message: "Nothing here matches “\(model.search)”.")
        } else {
            List {
                summary
                ForEach(groups) { g in
                    let normal = g.rows.filter { !$0.isSystemFile }
                    let system = g.rows.filter(\.isSystemFile)
                    Section {
                        ForEach(normal) { CleanupLine(row: $0) }
                        if !system.isEmpty {
                            DisclosureGroup(isExpanded: $showSystem) {
                                ForEach(system) { CleanupLine(row: $0) }
                            } label: {
                                Label("\(system.count.formatted()) hidden system files (.DS_Store and similar): left alone, your Mac makes them again anyway",
                                      systemImage: "eye.slash")
                                    .font(.callout)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    } header: {
                        SectionTitle(title: g.title, count: g.rows.count, subtitle: g.explanation)
                            .textCase(nil)
                            .padding(.vertical, 4)
                    }
                }
            }
            .listStyle(.inset)
        }
    }

    private var summary: some View {
        let movable = index.cleanupGroups.flatMap(\.rows).filter(\.engineWillMove)
        let skipped = movable.filter { model.selections.skippedCleanup.contains($0.src) }
        let bytes = movable.filter { !model.selections.skippedCleanup.contains($0.src) }.reduce(Int64(0)) { $0 + $1.sizeBytes }
        return HStack(spacing: 10) {
            Image(systemName: "tray.and.arrow.down.fill").foregroundStyle(Color.accentColor)
            Text("Clean Up moves \((movable.count - skipped.count).formatted()) item\(movable.count - skipped.count == 1 ? "" : "s") (\(Format.bytes(bytes))) to the holding folder."
                 + (skipped.isEmpty ? "" : " You unticked \(skipped.count.formatted())."))
                .font(.callout)
            Spacer()
            if !movable.isEmpty {
                Button("Tick All") { model.selections.skippedCleanup.subtract(movable.map(\.src)) }.controlSize(.small)
                Button("Untick All") { model.selections.skippedCleanup.formUnion(movable.map(\.src)) }.controlSize(.small)
            }
        }
        .padding(.vertical, 6)
        .listRowSeparator(.hidden)
    }
}

private struct CleanupLine: View {
    @Environment(AppModel.self) private var model
    let row: CleanupRow

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            if row.engineWillMove {
                IncludeToggle(isOn: includeBinding, help: "Ticked: moved to the holding folder. Untick to leave it where it is.")
                    .padding(.top, 2)
            } else {
                Image(systemName: row.isSystemFile ? "eye.slash" : "minus.circle")
                    .foregroundStyle(.tertiary)
                    .frame(width: 16)
                    .padding(.top, 2)
            }
            VStack(alignment: .leading, spacing: 3) {
                PathText(path: row.src, font: .callout)
                Text(row.reason).font(.caption).foregroundStyle(.secondary)
                if let why = row.whyNot {
                    Text(why).font(.caption).foregroundStyle(.orange)
                }
            }
            Spacer()
            if row.sizeBytes > 0 {
                Text(Format.bytes(row.sizeBytes)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
        .opacity(row.engineWillMove && model.selections.skippedCleanup.contains(row.src) ? 0.5 : 1)
        .contextMenu {
            Button("Show in Finder") { model.reveal(relpath: row.src) }
                .disabled(model.report?.libraryReachable != true || model.readOnly)
        }
    }

    private var includeBinding: Binding<Bool> {
        Binding(get: { !model.selections.skippedCleanup.contains(row.src) },
                set: { on in
                    if on { model.selections.skippedCleanup.remove(row.src) } else { model.selections.skippedCleanup.insert(row.src) }
                })
    }
}

struct QualityView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex

    var body: some View {
        let rows = index.quality.filter { SearchKey.matches($0.searchKey, query: model.search) }
        if index.quality.isEmpty {
            EmptyStateView(symbol: "checkmark.circle", title: "No quality problems",
                           message: "Every movie is above your minimum quality and can be played.")
        } else if rows.isEmpty {
            EmptyStateView(symbol: "magnifyingglass", title: "No matches", message: "Nothing here matches “\(model.search)”.")
        } else {
            Table(rows) {
                TableColumn("Movie") { r in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(r.title).font(.body.weight(.medium))
                        PathText(path: r.folder, font: .caption)
                    }
                    .contextMenu {
                        Button("Show in Finder") { model.reveal(relpath: r.unitId) }
                            .disabled(model.report?.libraryReachable != true || model.readOnly)
                    }
                }
                .width(min: 220, ideal: 320)
                TableColumn("Problem") { r in
                    Pill(text: r.problemTitle, color: r.problem == "unreadable" || r.problem == "no_video_stream" ? .red : .orange)
                }
                .width(min: 120, ideal: 160)
                TableColumn("Details") { r in
                    Text(r.detail).font(.callout).foregroundStyle(.secondary).lineLimit(3)
                }
                .width(min: 200, ideal: 320)
                TableColumn("Picture") { r in Text(r.resolution).font(.callout.monospacedDigit()) }
                    .width(min: 90, ideal: 130)
                TableColumn("Size") { r in Text(Format.bytes(r.sizeBytes)).font(.callout.monospacedDigit()) }
                    .width(70)
                TableColumn("Suggestion") { r in
                    Text(r.suggestedTitle).font(.callout.weight(.medium))
                }
                .width(min: 100, ideal: 130)
            }
            .safeAreaInset(edge: .top) {
                Text("These are only listed. Media Fixer never removes a movie's only copy; find a better copy, or remove it yourself.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .background(.bar)
            }
        }
    }
}

struct AttentionView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex
    @State private var showAllArt = false

    var body: some View {
        let q = model.search
        let lookups = index.needsLookup.filter { SearchKey.matches($0.searchKey, query: q) }
        let art = index.missingArt.filter { SearchKey.matches($0.searchKey, query: q) }
        let left = index.leftAlone.filter { SearchKey.matches($0.searchKey, query: q) }
        let skipped = index.skipped.filter { SearchKey.matches($0.searchKey, query: q) }
        let partials = index.partials.filter { SearchKey.matches($0.searchKey, query: q) }
        let errors = index.errors.filter { SearchKey.matches($0.searchKey, query: q) }
        if lookups.isEmpty && art.isEmpty && left.isEmpty && skipped.isEmpty && partials.isEmpty && errors.isEmpty {
            EmptyStateView(symbol: "checkmark.circle", title: q.isEmpty ? "Nothing needs attention" : "No matches",
                           message: q.isEmpty ? "Every movie was identified and nothing was left out." : "Nothing here matches “\(q)”.")
        } else {
            List {
                if !lookups.isEmpty {
                    Section {
                        ForEach(lookups) { SimpleLine(row: $0, symbol: "questionmark.circle", tint: .indigo) }
                    } header: {
                        SectionTitle(title: "Need an online look-up", count: lookups.count,
                                     subtitle: "Media Fixer could not tell for sure which movie these are. Turn on online look-up in Settings and scan again.")
                            .textCase(nil)
                    }
                }
                if !left.isEmpty {
                    Section {
                        ForEach(left) { SimpleLine(row: $0, symbol: "lock", tint: .orange) }
                    } header: {
                        SectionTitle(title: "Keep their current names", count: left.count, subtitle: "Rename & Organize leaves these movies as they are, and says why.")
                            .textCase(nil)
                    }
                }
                if !skipped.isEmpty {
                    Section {
                        ForEach(skipped) { SimpleLine(row: $0, symbol: "lock", tint: .secondary) }
                    } header: {
                        SectionTitle(title: "Never touched", count: skipped.count, subtitle: "Folders Media Fixer always leaves alone.")
                            .textCase(nil)
                    }
                }
                if !partials.isEmpty {
                    Section {
                        ForEach(partials) { SimpleLine(row: $0, symbol: "arrow.down.circle.dotted", tint: .blue) }
                    } header: {
                        SectionTitle(title: "Unfinished downloads", count: partials.count, subtitle: "Their folders are never touched.")
                            .textCase(nil)
                    }
                }
                if !errors.isEmpty {
                    Section {
                        ForEach(errors) { SimpleLine(row: $0, symbol: "exclamationmark.triangle", tint: .red) }
                    } header: {
                        SectionTitle(title: "Could not be read", count: errors.count, subtitle: "Folders that could not be opened during the scan.")
                            .textCase(nil)
                    }
                }
                if !art.isEmpty {
                    Section {
                        ForEach(showAllArt || !q.isEmpty ? art : Array(art.prefix(60))) { r in
                            HStack(alignment: .top) {
                                SimpleLine(row: r, symbol: "photo.badge.exclamationmark", tint: .teal)
                                Spacer()
                                HStack(spacing: 4) {
                                    ForEach(r.extra, id: \.self) { Pill(text: $0, color: .teal) }
                                }
                            }
                        }
                        if art.count > 60 && !showAllArt && q.isEmpty {
                            Button("Show all \(art.count.formatted())") { showAllArt = true }
                        }
                    } header: {
                        SectionTitle(title: "Missing artwork", count: art.count,
                                     subtitle: "Movies without a full set of pictures (poster, fan art, clear logo, clear art, banner, disc art, landscape).")
                            .textCase(nil)
                    }
                }
            }
            .listStyle(.inset)
        }
    }
}

struct SimpleLine: View {
    let row: SimpleRow
    let symbol: String
    let tint: Color

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol).foregroundStyle(tint).frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(row.title).font(.callout.weight(.medium)).textSelection(.enabled)
                if !row.detail.isEmpty { Text(row.detail).font(.caption).foregroundStyle(.secondary).textSelection(.enabled) }
                if !row.extra.isEmpty && row.sizeBytes > 0 {
                    Text(row.extra.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
            if row.sizeBytes > 0 { Text(Format.bytes(row.sizeBytes)).font(.callout.monospacedDigit()).foregroundStyle(.secondary) }
        }
        .padding(.vertical, 2)
    }
}
