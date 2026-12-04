import PlexFixerKit
import SwiftUI

struct CollectionsView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex
    @State private var selected: String?

    private let grid = [GridItem(.adaptive(minimum: 150, maximum: 190), spacing: 18)]

    var body: some View {
        let q = FoldedQuery(model.search)
        let rows = index.collections.filter { q.matches($0.searchKey) }
        if index.collections.isEmpty {
            EmptyStateView(symbol: "rectangle.stack", title: String(localized: "No collections"),
                           message: String(localized: "No series with two or more movies were found. You can change the minimum in Settings › Naming."))
        } else if rows.isEmpty {
            EmptyStateView(symbol: "magnifyingglass", title: String(localized: "No matches"), message: String(localized: "No collection matches “\(model.search)”."))
        } else {
            HSplitView {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        Text("Series folders keep Finder tidy; your media server builds its own collections.")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                        LazyVGrid(columns: grid, spacing: 20) {
                            ForEach(rows) { c in
                                let isSelected = c.name == (selected ?? rows.first?.name)
                                Button { selected = c.name } label: {
                                    CollectionTile(collection: c, posterURL: posterURL(c), selected: isSelected)
                                }
                                .buttonStyle(.plain)
                                .accessibilityLabel("\(c.name), \(c.movies.count) movies")
                                .accessibilityHint("Shows the movies in this collection.")
                                .accessibilityAddTraits(isSelected ? [.isSelected] : [])
                            }
                        }
                    }
                    .padding(18)
                }
                .frame(minWidth: 420)
                if let name = selected ?? rows.first?.name, let c = index.collections.first(where: { $0.name == name }) {
                    CollectionDetail(collection: c, index: index)
                        .frame(minWidth: 300, idealWidth: 360, maxWidth: 480)
                }
            }
        }
    }

    private func posterURL(_ c: CollectionRow) -> URL? {
        guard let report = model.report, report.libraryReachable, !model.readOnly,
              let rel = c.movies.first(where: { $0.posterRelpath != nil })?.posterRelpath else { return nil }
        return URL(fileURLWithPath: report.root).appendingPathComponent(rel)
    }
}

private struct CollectionTile: View {
    let collection: CollectionRow
    let posterURL: URL?
    let selected: Bool
    @State private var hovering = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ZStack(alignment: .bottomTrailing) {
                // A small stack of cards behind the poster.
                RoundedRectangle(cornerRadius: 10).fill(tint.opacity(0.25)).offset(x: 6, y: -6)
                RoundedRectangle(cornerRadius: 10).fill(tint.opacity(0.45)).offset(x: 3, y: -3)
                PosterImage(url: posterURL, title: collection.name, tint: tint)
                Text("\(collection.movies.count)")
                    .font(.caption.weight(.bold))
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(.ultraThickMaterial, in: Capsule())
                    .padding(6)
            }
            .aspectRatio(2.0 / 3.0, contentMode: .fit)
            .scaleEffect(hovering ? 1.03 : 1)
            .animation(.easeOut(duration: 0.15), value: hovering)
            Text(collection.name).font(.callout.weight(.semibold)).lineLimit(2)
            Text("\(collection.movies.count) movies · \(Format.bytes(collection.totalBytes))")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(6)
        .background(selected ? Color.accentColor.opacity(0.15) : .clear, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.accentColor, lineWidth: selected ? 2 : 0))
        .contentShape(RoundedRectangle(cornerRadius: 12))
        .onHover { hovering = $0 }
    }

    private var tint: Color {
        let palette: [Color] = [.purple, .indigo, .blue, .teal, .pink, .orange, .red, .mint, .cyan, .brown]
        let h = collection.name.unicodeScalars.reduce(0) { ($0 &* 31 &+ Int($1.value)) & 0xFFFF }
        return palette[h % palette.count]
    }
}

private struct CollectionDetail: View {
    @Environment(AppModel.self) private var model
    let collection: CollectionRow
    let index: LibraryIndex
    @State private var sel: Set<String> = []

    var body: some View {
        List(selection: $sel) {
            Section {
                ForEach(collection.movies) { m in
                    HStack(alignment: .top, spacing: 10) {
                        Text(m.year.map(String.init) ?? "—")
                            .font(.callout.monospacedDigit())
                            .foregroundStyle(.secondary)
                            .frame(width: 40, alignment: .leading)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(m.title).font(.callout.weight(.medium))
                            if let t = m.targetFolder, t != m.folder {
                                BeforeAfter(before: m.folder, after: t)
                            } else {
                                PathText(path: m.folder, font: .caption)
                            }
                        }
                        Spacer()
                        Pill(text: m.quality.rawValue, color: m.quality.color)
                    }
                    .padding(.vertical, 2)
                    .tag(m.id)
                    .removedStyle(unit: m.id, index: index, model: model)
                }
            } header: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(collection.name).font(.title2.weight(.bold)).foregroundStyle(.primary)
                    Text("\(collection.movies.count) movies in one folder: \(collection.name)/")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                .textCase(nil)
                .padding(.vertical, 6)
            }
        }
        .listStyle(.inset)
        // Rows carry unit ids: trash the movie folder, or every part of the movie.
        .fileSelection(sel) { ids in index.filePaths(forUnits: ids) }
    }
}
