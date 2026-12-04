import PlexFixerKit
import SwiftUI

/// The search query folded once per body evaluation (not once per row).
struct FoldedQuery {
    let raw: String
    let key: String
    init(_ raw: String) { self.raw = raw; key = SearchKey.make(raw) }
    var isEmpty: Bool { key.isEmpty }
    func matches(_ searchKey: String) -> Bool { key.isEmpty || searchKey.contains(key) }
}

extension View {
    /// Greys out a movie row once anything of that movie (its folder, or any of its
    /// parts) was moved to the Trash.
    func removedStyle(unit id: String, index: LibraryIndex, model: AppModel) -> some View {
        let gone = model.isTrashed(id) || index.filePaths(forUnit: id).contains(where: model.isTrashed)
        return self.opacity(gone ? 0.4 : 1).strikethrough(gone)
    }
}

extension LibraryIndex {
    /// "Move to Trash…" with what really goes: the movie folder, or the movie's files.
    func trashButtonTitle(forUnits ids: Set<String>) -> String {
        guard !ids.isEmpty else { return String(localized: "Move to Trash…") }
        let folders = ids.allSatisfy(trashesFolder(forUnit:))
        if ids.count == 1 { return folders ? String(localized: "Move Movie Folder to Trash…") : String(localized: "Move Movie to Trash…") }
        return folders ? String(localized: "Move \(String(ids.count)) Movie Folders to Trash…") : String(localized: "Move \(String(ids.count)) Movies to Trash…")
    }
}

struct CleanupView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex
    @State private var showSystem = false
    @State private var sel: Set<String> = []

    var body: some View {
        let q = FoldedQuery(model.search)
        let groups = index.cleanupGroups.compactMap { g -> CleanupGroup? in
            let rows = g.rows.filter { q.matches($0.searchKey) }
            return rows.isEmpty ? nil : CleanupGroup(id: g.id, title: g.title, explanation: g.explanation, rows: rows)
        }
        if index.cleanupGroups.isEmpty {
            EmptyStateView(symbol: "sparkles", title: String(localized: "Nothing to clean up"),
                           message: String(localized: "No junk files, sample clips or leftover folders were found."))
        } else if groups.isEmpty {
            EmptyStateView(symbol: "magnifyingglass", title: String(localized: "No matches"), message: String(localized: "Nothing here matches “\(model.search)”."))
        } else {
            List(selection: $sel) {
                summary
                ForEach(groups) { g in
                    let normal = g.rows.filter { !$0.isSystemFile }
                    let system = g.rows.filter(\.isSystemFile)
                    Section {
                        ForEach(normal) { CleanupLine(row: $0).tag($0.src) }
                        if !system.isEmpty {
                            DisclosureGroup(isExpanded: $showSystem) {
                                ForEach(system) { CleanupLine(row: $0).tag($0.src) }
                            } label: {
                                Label(system.count == 1 ? String(localized: "1 hidden system file (.DS_Store and similar): left alone, your Mac makes them again anyway")
                                      : String(localized: "\(system.count.formatted()) hidden system files (.DS_Store and similar): left alone, your Mac makes them again anyway"),
                                      systemImage: "eye.slash")
                                    .font(.callout)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    } header: {
                        // Count only what Clean Up really moves (not the hidden system files it leaves).
                        SectionTitle(title: g.title, count: g.rows.filter(\.engineWillMove).count, subtitle: g.explanation)
                            .textCase(nil)
                            .padding(.vertical, 4)
                    }
                }
            }
            .listStyle(.inset)
            .fileSelection(sel, visible: Set(groups.flatMap { $0.rows.map(\.src) }))
        }
    }

    private var summary: some View {
        let movable = index.cleanupGroups.flatMap(\.rows).filter { $0.engineWillMove && ["junk", "sample", "leftover"].contains($0.category) }
        let skipped = movable.filter { model.selections.skippedCleanup.contains($0.src) }
        let bytes = movable.filter { !model.selections.skippedCleanup.contains($0.src) }.reduce(Int64(0)) { $0 + $1.sizeBytes }
        let moving = movable.count - skipped.count
        return HStack(spacing: 10) {
            Image(systemName: "tray.and.arrow.down.fill").foregroundStyle(Color.accentColor)
            Text((moving == 1 ? String(localized: "Clean Up moves 1 item (\(Format.bytes(bytes))) to the holding folder.")
                  : String(localized: "Clean Up moves \(moving.formatted()) items (\(Format.bytes(bytes))) to the holding folder."))
                 + (skipped.isEmpty ? "" : " " + String(localized: "You deselected \(skipped.count.formatted()).")))
                .font(.callout)
            Spacer()
            if !movable.isEmpty {
                Button("Select All") { model.selections.skippedCleanup.subtract(movable.map(\.src)) }.controlSize(.small)
                Button("Deselect All") { model.selections.skippedCleanup.formUnion(movable.map(\.src)) }.controlSize(.small)
            }
            Button { model.requestFix(.cleanup) } label: { Label("Clean Up…", systemImage: "sparkles") }
                .buttonStyle(.borderedProminent)
                .disabled(model.readiness(for: .cleanup) != .ok)
                .help("Move only junk files, samples and leftovers to the holding folder. Duplicates are not touched.")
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
                IncludeToggle(isOn: includeBinding, help: String(localized: "Checked: moved to the holding folder. Uncheck it to leave it where it is."),
                              label: String(localized: "Move \((row.src as NSString).lastPathComponent) to the holding folder"))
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
        .removedStyle(row.src, model: model)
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
    @State private var sel: Set<String> = []

    var body: some View {
        let q = FoldedQuery(model.search)
        let rows = index.quality.filter { q.matches($0.searchKey) }
        let unitOf = Dictionary(index.quality.map { ($0.id, $0.unitId) }, uniquingKeysWith: { a, _ in a })
        // A search can hide selected rows; only the rows on screen count, the same as .fileSelection.
        let visibleIDs = Set(rows.map(\.id))
        let selectedUnits = Set(SelectionMath.onlyVisible(sel, visible: visibleIDs).compactMap { unitOf[$0] })
        if index.quality.isEmpty {
            EmptyStateView(symbol: "checkmark.circle", title: String(localized: "No quality problems"),
                           message: String(localized: "Every movie is above your minimum quality and can be played."))
        } else if rows.isEmpty {
            EmptyStateView(symbol: "magnifyingglass", title: String(localized: "No matches"), message: String(localized: "Nothing here matches “\(model.search)”."))
        } else {
            Table(rows, selection: $sel) {
                TableColumn("Movie") { r in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(r.title).font(.body.weight(.medium))
                        PathText(path: r.folder, font: .caption)
                    }
                    .removedStyle(unit: r.unitId, index: index, model: model)
                }
                .width(min: 180, ideal: 280)
                TableColumn("Problem") { r in
                    Pill(text: r.problemTitle, color: r.problem == "unreadable" || r.problem == "no_video_stream" ? .red : .orange)
                }
                .width(min: 110, ideal: 150)
                TableColumn("Details") { r in
                    Text(r.detail).font(.callout).foregroundStyle(.secondary).lineLimit(3)
                        .help(r.detail)
                }
                .width(min: 160, ideal: 300)
                TableColumn("Picture") { r in
                    // "1080p · 1920x1080" on two short lines, so it fits the narrow column.
                    Text(r.resolution.replacingOccurrences(of: " · ", with: "\n"))
                        .font(.callout.monospacedDigit())
                        .lineLimit(2)
                        .help(r.resolution)
                }
                .width(90)
                TableColumn("Size") { r in Text(Format.bytes(r.sizeBytes)).font(.callout.monospacedDigit()) }
                    .width(70)
                TableColumn("Suggestion") { r in
                    Text(r.suggestedTitle).font(.callout.weight(.medium))
                }
                .width(min: 90, ideal: 120)
            }
            .fileSelection(sel, visible: visibleIDs) { ids in
                index.filePaths(forUnits: ids.compactMap { unitOf[$0] })
            }
            .safeAreaInset(edge: .top) {
                HStack(spacing: 10) {
                    Text("These are your only copy, so Media Fixer leaves them alone. Find a better copy, or select them and choose Move to Trash.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    if !selectedUnits.isEmpty {
                        Button(role: .destructive) {
                            model.requestTrash(index.filePaths(forUnits: selectedUnits))
                        } label: {
                            Label(index.trashButtonTitle(forUnits: selectedUnits), systemImage: "trash")
                        }
                        .disabled(!model.canTouchFiles || model.isBusy)
                        .help(selectedUnits.allSatisfy(index.trashesFolder(forUnit:))
                              ? "Moves the whole movie folder to the Trash."
                              : "Moves every part of the movie to the Trash.")
                    }
                }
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
    @State private var sel: Set<String> = []

    /// Group names, used the same way everywhere.
    static let lookupTitle = String(localized: "Need an online look-up")
    static let leftAloneTitle = String(localized: "Left alone (something's in the way)")

    var body: some View {
        let q = FoldedQuery(model.search)
        let lookups = index.needsLookup.filter { q.matches($0.searchKey) }
        let art = index.missingArt.filter { q.matches($0.searchKey) }
        let left = index.leftAlone.filter { q.matches($0.searchKey) }
        let skipped = index.skipped.filter { q.matches($0.searchKey) }
        let partials = index.partials.filter { q.matches($0.searchKey) }
        let errors = index.errors.filter { q.matches($0.searchKey) }
        if lookups.isEmpty && art.isEmpty && left.isEmpty && skipped.isEmpty && partials.isEmpty && errors.isEmpty {
            EmptyStateView(symbol: "checkmark.circle", title: q.isEmpty ? String(localized: "Nothing needs attention") : String(localized: "No matches"),
                           message: q.isEmpty ? String(localized: "Every movie was identified and nothing was left out.") : String(localized: "Nothing here matches “\(q.raw)”."))
        } else {
            List(selection: $sel) {
                if !lookups.isEmpty {
                    Section {
                        ForEach(lookups) { SimpleLine(row: $0, symbol: "questionmark.circle", tint: .indigo, index: index).tag($0.id) }
                    } header: {
                        HStack(alignment: .top) {
                            SectionTitle(title: Self.lookupTitle, count: lookups.count,
                                         subtitle: String(localized: "Media Fixer could not tell for sure which movie these are, so Rename & Organize leaves their names alone."))
                            Spacer()
                            SettingsLink { Text("Turn On Online Look-up…") }
                                .help("Open Settings, turn on online look-up, then scan again.")
                        }
                        .textCase(nil)
                    }
                }
                if !left.isEmpty {
                    Section {
                        ForEach(left) { SimpleLine(row: $0, symbol: "lock", tint: .orange, index: index).tag($0.id) }
                    } header: {
                        SectionTitle(title: Self.leftAloneTitle, count: left.count,
                                     subtitle: String(localized: "Rename & Organize keeps these movies' names as they are. Each one says what is in the way."))
                            .textCase(nil)
                    }
                }
                if !skipped.isEmpty {
                    Section {
                        ForEach(skipped) { SimpleLine(row: $0, symbol: "lock", tint: .secondary).tag($0.id) }
                    } header: {
                        SectionTitle(title: String(localized: "Never touched"), count: skipped.count, subtitle: String(localized: "Folders Media Fixer always leaves alone."))
                            .textCase(nil)
                    }
                }
                if !partials.isEmpty {
                    Section {
                        ForEach(partials) { SimpleLine(row: $0, symbol: "arrow.down.circle.dotted", tint: .blue).tag($0.id) }
                    } header: {
                        SectionTitle(title: String(localized: "Unfinished downloads"), count: partials.count, subtitle: String(localized: "Their folders are never touched."))
                            .textCase(nil)
                    }
                }
                if !errors.isEmpty {
                    Section {
                        ForEach(errors) { SimpleLine(row: $0, symbol: "exclamationmark.triangle", tint: .red) }
                    } header: {
                        SectionTitle(title: String(localized: "Could not be read"), count: errors.count, subtitle: String(localized: "Folders that could not be opened during the scan."))
                            .textCase(nil)
                    }
                }
                if !art.isEmpty {
                    Section {
                        ForEach(showAllArt || !q.isEmpty ? art : Array(art.prefix(60))) { r in
                            HStack(alignment: .top) {
                                SimpleLine(row: r, symbol: "photo.badge.exclamationmark", tint: .teal, index: index)
                                Spacer()
                                HStack(spacing: 4) {
                                    ForEach(r.extra, id: \.self) { Pill(text: $0, color: .teal) }
                                }
                            }
                            .tag(r.id)
                        }
                        if art.count > 60 && !showAllArt && q.isEmpty {
                            Button("Show all \(art.count.formatted())") { showAllArt = true }
                        }
                    } header: {
                        HStack(alignment: .top) {
                            SectionTitle(title: String(localized: "Missing artwork"), count: art.count,
                                         subtitle: String(localized: "Movies without a full set of pictures (poster, fan art, clear logo, clear art, banner, disc art, landscape)."))
                            Spacer()
                            Button { model.requestFix(.artwork) } label: { Label("Download Missing Artwork…", systemImage: "photo.badge.arrow.down") }
                                .buttonStyle(.borderedProminent)
                                .disabled(model.readiness(for: .artwork) != .ok)
                                .help("Only adds poster, background and logo pictures to the movie folders. Nothing is moved or renamed.")
                        }
                        .textCase(nil)
                    }
                }
            }
            .listStyle(.inset)
            // Movie rows carry unit ids: trash the whole movie (folder or every part), not just part 1.
            // Scan-error rows ("e0", ...) are messages, not files: never trash them.
            .fileSelection(sel, visible: Set(lookups.map(\.id) + left.map(\.id) + skipped.map(\.id) + partials.map(\.id)
                                             + (showAllArt || !q.isEmpty ? art : Array(art.prefix(60))).map(\.id))) { ids in
                let errorIds = Set(index.errors.map(\.id))
                return index.filePaths(forUnits: ids.filter { !errorIds.contains($0) })
            }
        }
    }
}

struct SimpleLine: View {
    @Environment(AppModel.self) private var model
    let row: SimpleRow
    let symbol: String
    let tint: Color
    /// Set for movie rows (their id is a unit id).
    var index: LibraryIndex? = nil

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol).foregroundStyle(tint).frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(row.title).font(.callout.weight(.medium)).textSelection(.enabled)
                // The folder, so two movies with the same title can be told apart.
                if !row.folder.isEmpty && row.folder != row.detail {
                    PathText(path: row.folder + "/", font: .caption)
                }
                if !row.detail.isEmpty { Text(row.detail).font(.caption).foregroundStyle(.secondary).textSelection(.enabled) }
                if !row.extra.isEmpty && row.sizeBytes > 0 {
                    Text(row.extra.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
            if row.sizeBytes > 0 { Text(Format.bytes(row.sizeBytes)).font(.callout.monospacedDigit()).foregroundStyle(.secondary) }
        }
        .padding(.vertical, 2)
        .modifier(RemovedRow(id: row.id, index: index))
    }
}

private struct RemovedRow: ViewModifier {
    @Environment(AppModel.self) private var model
    let id: String
    let index: LibraryIndex?

    func body(content: Content) -> some View {
        if let index {
            content.removedStyle(unit: id, index: index, model: model)
        } else {
            content.removedStyle(id, model: model)
        }
    }
}
