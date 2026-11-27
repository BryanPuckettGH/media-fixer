import Charts
import PlexFixerKit
import SwiftUI

struct OverviewView: View {
    @Environment(AppModel.self) private var model
    let index: LibraryIndex

    private let grid = [GridItem(.adaptive(minimum: 200, maximum: 320), spacing: 14)]

    var body: some View {
        let n = index.numbers
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                header(n)
                LazyVGrid(columns: grid, spacing: 14) {
                    spaceCard(n)
                    StatCard(title: "Duplicate movies", value: n.duplicateGroups.formatted(),
                             detail: n.duplicateGroups == 0 ? "No movie is there twice" : "\(n.duplicateAuto.formatted()) clear-cut, \(n.duplicateReview.formatted()) need a look",
                             symbol: "square.on.square", tint: .orange,
                             action: index.duplicates.isEmpty ? nil : { model.section = .duplicates })
                    StatCard(title: "Low quality", value: n.lowQuality.formatted(),
                             detail: "Very low resolution or can't be played", symbol: "eye.trianglebadge.exclamationmark",
                             tint: .red, action: index.quality.isEmpty ? nil : { model.section = .quality })
                    StatCard(title: "Junk & samples", value: n.junkAndSamples.formatted(),
                             detail: n.junkLeftAlone > 0 ? "\(n.junkLeftAlone.formatted()) more are left alone (hidden system files and such)" : "Download leftovers and sample clips",
                             symbol: "sparkles", tint: .pink,
                             action: index.cleanupGroups.isEmpty ? nil : { model.section = .cleanup })
                    StatCard(title: "Folders to tidy", value: n.foldersToTidy.formatted(),
                             detail: n.foldersKeptAsIs > 0 ? "\(n.foldersKeptAsIs.formatted()) more keep their names on purpose" : "Get clean names",
                             symbol: "character.cursor.ibeam", tint: .blue,
                             action: n.foldersToTidy == 0 ? nil : { model.section = .rename })
                    StatCard(title: "Collections", value: n.collections.formatted(),
                             detail: "Series grouped in one folder, like Harry Potter", symbol: "rectangle.stack",
                             tint: .purple, action: index.collections.isEmpty ? nil : { model.section = .collections })
                    StatCard(title: "Missing artwork", value: n.missingArt.formatted(),
                             detail: "Movies without a full set of pictures", symbol: "photo.on.rectangle.angled",
                             tint: .teal, action: index.missingArt.isEmpty ? nil : { model.section = .attention })
                    StatCard(title: "Need a look-up", value: n.needsLookup.formatted(),
                             detail: "Movies that could not be identified for sure", symbol: "magnifyingglass",
                             tint: .indigo, action: index.needsLookup.isEmpty ? nil : { model.section = .attention })
                }
                QualityChart(buckets: index.buckets, total: n.totalBytes, movies: n.movies, probed: n.probed)
                previewNote
            }
            .padding(22)
        }
    }

    /// The card opens the section the space really comes from, never an empty list.
    private func spaceCard(_ n: OverviewNumbers) -> StatCard {
        let dupBytes = index.duplicates.reduce(Int64(0)) { $0 + $1.reclaimBytes }
        let junkBytes = index.cleanupGroups.flatMap(\.rows).filter(\.engineWillMove).reduce(Int64(0)) { $0 + $1.sizeBytes }
        let total = max(n.freeBytes, dupBytes + junkBytes)
        var parts: [String] = []
        if dupBytes > 0 { parts.append("\(Format.bytes(dupBytes)) of duplicate copies") }
        if junkBytes > 0 { parts.append("\(Format.bytes(junkBytes)) of junk files") }
        let detail = parts.isEmpty ? "Nothing to free up" : parts.joined(separator: ", ")
        let target: ResultSection? = (!index.duplicates.isEmpty && dupBytes > 0) ? .duplicates
            : (junkBytes > 0 && !index.cleanupGroups.isEmpty ? .cleanup : nil)
        return StatCard(title: "Space you can free", value: Format.bytes(total), detail: detail,
                 symbol: "externaldrive.badge.minus", tint: .green,
                 action: target.map { t in { model.section = t } })
    }

    private func header(_ n: OverviewNumbers) -> some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 4) {
                Text("\(n.movies.formatted()) movies · \(Format.bytes(n.totalBytes))")
                    .font(.title.weight(.bold))
                Text(model.report.map { $0.root } ?? "")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .textSelection(.enabled)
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

/// Donut of the library by picture quality, with a size bar next to it.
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
                    Pill(text: "guessed from the names", color: .orange)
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
            Chart(buckets) { b in
                BarMark(x: .value("Size", Double(b.bytes) / unit.divisor))
                    .foregroundStyle(b.quality.color.gradient)
            }
            .chartXAxis {
                AxisMarks { v in
                    AxisValueLabel { if let d = v.as(Double.self) { Text(Format.bytes(Int64(d * unit.divisor))) } }
                }
            }
            .chartLegend(.hidden)
            .frame(maxWidth: .infinity)
            .frame(height: 44)
            Text("Total size: \(Format.bytes(total))").font(.caption).foregroundStyle(.secondary)
        }
        .frame(minWidth: 320, maxWidth: .infinity)
    }

    /// TB for big libraries, GB or MB for small ones.
    private var unit: (divisor: Double, name: String) {
        let t = Double(buckets.reduce(Int64(0)) { $0 + $1.bytes })
        if t >= 2e12 { return (1e12, "TB") }
        if t >= 2e9 { return (1e9, "GB") }
        return (1e6, "MB")
    }

    private func percent(_ c: Int) -> String {
        guard movies > 0 else { return "" }
        let p = Double(c) / Double(max(movies, buckets.reduce(0) { $0 + $1.count })) * 100
        return p < 1 && p > 0 ? "<1%" : "\(Int(p.rounded()))%"
    }
}
