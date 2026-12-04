import Charts
import PlexFixerKit
import SwiftUI

struct OverviewView: View {
    @Environment(AppModel.self) private var model
    /// Library Stats (insights). Optional: the cards that use it are left out without it.
    @Environment(LibraryToolsStore.self) private var tools: LibraryToolsStore?
    let index: LibraryIndex

    private let grid = [GridItem(.adaptive(minimum: 200, maximum: 320), spacing: 14)]

    var body: some View {
        let n = index.numbers
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                header(n)
                LazyVGrid(columns: grid, spacing: 14) {
                    spaceCard(n)
                    StatCard(title: String(localized: "Duplicate movies"), value: n.duplicateGroups.formatted(),
                             detail: n.duplicateGroups == 0 ? String(localized: "No movie is there twice") : String(localized: "\(n.duplicateAuto.formatted()) safe to remove, \(n.duplicateReview.formatted()) need a look"),
                             symbol: "square.on.square", tint: .orange,
                             action: index.duplicates.isEmpty ? nil : { model.section = .duplicates })
                    StatCard(title: String(localized: "Low quality"), value: n.lowQuality.formatted(),
                             detail: String(localized: "Very low resolution or can't be played"), symbol: "exclamationmark.triangle",
                             tint: .red, action: index.quality.isEmpty ? nil : { model.section = .quality })
                    StatCard(title: String(localized: "Junk & samples"), value: n.junkAndSamples.formatted(),
                             detail: n.junkLeftAlone > 0 ? String(localized: "\(n.junkLeftAlone.formatted()) more are left alone (hidden system files and such)") : String(localized: "Download leftovers and sample clips"),
                             symbol: "sparkles", tint: .pink,
                             action: index.cleanupGroups.isEmpty ? nil : { model.section = .cleanup })
                    StatCard(title: String(localized: "Folders to tidy"), value: n.foldersToTidy.formatted(),
                             detail: n.foldersKeptAsIs > 0 ? String(localized: "\(n.foldersKeptAsIs.formatted()) more keep their names on purpose") : String(localized: "Get clean names"),
                             symbol: "character.cursor.ibeam", tint: .blue,
                             action: n.foldersToTidy == 0 ? nil : { model.section = .rename })
                    StatCard(title: String(localized: "Collections"), value: n.collections.formatted(),
                             detail: String(localized: "Series grouped in one folder, like Harry Potter"), symbol: "rectangle.stack",
                             tint: .purple, action: index.collections.isEmpty ? nil : { model.section = .collections })
                    StatCard(title: String(localized: "Missing artwork"), value: n.missingArt.formatted(),
                             detail: String(localized: "Movies without a full set of pictures"), symbol: "photo.on.rectangle.angled",
                             tint: .teal, action: index.missingArt.isEmpty ? nil : { model.section = .attention })
                    StatCard(title: String(localized: "Need an online look-up"), value: n.needsLookup.formatted(),
                             detail: String(localized: "Movies that could not be identified for sure"), symbol: "magnifyingglass",
                             tint: .indigo, action: index.needsLookup.isEmpty ? nil : { model.section = .attention })
                    if let ins = currentInsights { spaceHogsCard(ins) }
                }
                if let ins = currentInsights, !ins.highlights.isEmpty { highlightsCard(ins) }
                QualityChart(buckets: index.buckets, total: n.totalBytes, movies: n.movies, probed: n.probed)
                previewNote
            }
            .padding(22)
        }
        .task(id: model.report?.reportDir) {
            if let tools, let dir = model.report?.reportDir, model.report?.type == .movies { tools.ensureInsights(reportDir: dir) }
        }
    }

    /// Insights for the report on screen (nil while they are worked out, or without the store).
    private var currentInsights: LibraryInsights? {
        guard let tools, let dir = model.report?.reportDir, tools.insightsReportDir == dir else { return nil }
        return tools.insights
    }

    /// Library Stats is a section the window may not have yet; the cards stay put either way.
    private var statsAction: (() -> Void)? {
        guard let stats = ResultSection(rawValue: "stats") else { return nil }
        return { model.section = stats }
    }

    private func spaceHogsCard(_ ins: LibraryInsights) -> StatCard {
        let t = ins.totals
        return StatCard(title: String(localized: "Space hogs"), value: t.spaceHogs.formatted(),
                        detail: t.spaceHogs == 0
                            ? String(localized: "No file is much bigger than others of its quality")
                            : String(localized: "About \(Format.bytes(t.spaceHogsExtraBytes)) more than usual: could be re-encoded or replaced"),
                        symbol: "scalemass", tint: .brown, action: statsAction)
    }

    private func highlightsCard(_ ins: LibraryInsights) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Highlights").font(.title3.weight(.semibold))
                Spacer()
                if let statsAction {
                    Button("All Library Stats", action: statsAction).controlSize(.small)
                }
            }
            ForEach(Array(ins.highlights.prefix(5).enumerated()), id: \.offset) { _, line in
                Label { Text(line).fixedSize(horizontal: false, vertical: true) } icon: {
                    Image(systemName: "sparkle").foregroundStyle(.yellow)
                }
                .font(.callout)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .cardBackground()
    }

    /// Headline: what one click frees now (clear-cut duplicates + junk the engine moves).
    /// The duplicates that need a look come in the detail line. The card opens the section
    /// the space really comes from, never an empty list.
    private func spaceCard(_ n: OverviewNumbers) -> StatCard {
        let autoDupBytes = index.duplicates.filter { !$0.needsLook }.reduce(Int64(0)) { $0 + $1.reclaimBytes }
        let reviewGroups = index.duplicates.filter { $0.needsLook && $0.reclaimBytes > 0 }
        let reviewBytes = reviewGroups.reduce(Int64(0)) { $0 + $1.reclaimBytes }
        let junkBytes = index.cleanupGroups.flatMap(\.rows).filter(\.engineWillMove).reduce(Int64(0)) { $0 + $1.sizeBytes }
        let now = autoDupBytes + junkBytes
        let detail: String
        if !reviewGroups.isEmpty {
            let later = String(localized: "up to \(Format.bytes(now + reviewBytes)) after you check \(reviewGroups.count.formatted())")
            detail = now > 0 ? String(localized: "\(Format.bytes(now)) now · \(later)") : String(localized: "Nothing in one click · \(later)")
        } else {
            var parts: [String] = []
            if autoDupBytes > 0 { parts.append(String(localized: "\(Format.bytes(autoDupBytes)) of duplicate copies")) }
            if junkBytes > 0 { parts.append(String(localized: "\(Format.bytes(junkBytes)) of junk files")) }
            detail = parts.isEmpty ? String(localized: "Nothing to free up") : parts.joined(separator: ", ")
        }
        let dupBytes = autoDupBytes + reviewBytes
        let target: ResultSection? = (!index.duplicates.isEmpty && dupBytes > 0) ? .duplicates
            : (junkBytes > 0 && !index.cleanupGroups.isEmpty ? .cleanup : nil)
        return StatCard(title: String(localized: "Space you can free in one click"), value: Format.bytes(now), detail: detail,
                 symbol: "externaldrive.badge.minus", tint: .green,
                 action: target.map { t in { model.section = t } })
    }

    private func header(_ n: OverviewNumbers) -> some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 4) {
                Text("\(n.movies.formatted()) movies · \(Format.bytes(n.totalBytes))")
                    .font(.title.weight(.bold))
                Text(((model.report?.root ?? "") as NSString).abbreviatingWithTildeInPath)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .textSelection(.enabled)
                    .help(model.report?.root ?? "")
            }
            Spacer()
        }
    }

    private var previewNote: some View {
        HStack(spacing: 10) {
            Image(systemName: "checkmark.shield.fill").foregroundStyle(.green).font(.title3)
            Text(model.reportIsStale
                 ? "Some changes were made since this scan. Scan again to see the library as it is now."
                 : "Nothing has been changed yet. This is a preview.")
                .font(.callout.weight(.medium))
        }
        .padding(.top, 4)
    }
}

/// Donut of the library by picture quality, with its legend next to it.
struct QualityChart: View {
    let buckets: [QualityBucket]
    let total: Int64
    let movies: Int
    let probed: Bool
    @State private var selectedCount: Int?

    var selectedBucket: QualityBucket? {
        guard let v = selectedCount else { return nil }
        var running = 0
        for b in buckets {
            running += b.count
            if v <= running { return b }
        }
        return nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Picture quality").font(.title3.weight(.semibold))
                if !probed {
                    Pill(text: String(localized: "guessed from the names"), color: .orange)
                }
                Spacer()
            }
            if buckets.isEmpty {
                Text("No movies were found.").foregroundStyle(.secondary)
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .center, spacing: 30) { donut; legend.frame(maxWidth: .infinity) }
                    VStack(alignment: .center, spacing: 20) { donut; legend.frame(maxWidth: .infinity) }
                }
            }
        }
        .cardBackground()
    }

    private var donut: some View {
        Chart(buckets) { b in
            SectorMark(angle: .value("Movies", b.count), innerRadius: .ratio(0.62), angularInset: 1.5)
                .cornerRadius(4)
                .foregroundStyle(b.quality.color.gradient)
                .opacity(selectedBucket == nil || selectedBucket?.quality == b.quality ? 1 : 0.4)
        }
        .chartAngleSelection(value: $selectedCount)
        .chartLegend(.hidden)
        .chartBackground { proxy in
            GeometryReader { geo in
                if let frame = proxy.plotFrame {
                    let rect = geo[frame]
                    VStack(spacing: 2) {
                        Text((selectedBucket?.count ?? movies).formatted())
                            .font(.title.weight(.bold)).monospacedDigit()
                        Text(selectedBucket?.quality.rawValue ?? "movies")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    .position(x: rect.midX, y: rect.midY)
                }
            }
        }
        .frame(width: 220, height: 220)
    }

    private var legend: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(buckets) { b in
                HStack(spacing: 10) {
                    Circle().fill(b.quality.color.gradient).frame(width: 12, height: 12)
                    Text(b.quality.rawValue).font(.callout.weight(.medium))
                    Spacer(minLength: 12)
                    Text(b.count.formatted()).font(.callout.monospacedDigit()).frame(width: 60, alignment: .trailing)
                    Text(percent(b.count)).font(.callout.monospacedDigit()).foregroundStyle(.secondary).frame(width: 48, alignment: .trailing)
                    Text(Format.bytes(b.bytes)).font(.callout.monospacedDigit()).foregroundStyle(.secondary).frame(width: 80, alignment: .trailing)
                }
            }
            Divider()
            Text("Total size: \(Format.bytes(total))").font(.caption).foregroundStyle(.secondary)
        }
        .frame(minWidth: 320, maxWidth: .infinity)
    }

    private func percent(_ c: Int) -> String {
        guard movies > 0 else { return "" }
        let p = Double(c) / Double(max(movies, buckets.reduce(0) { $0 + $1.count })) * 100
        return p < 1 && p > 0 ? "<1%" : "\(Int(p.rounded()))%"
    }
}
