import Charts
import PlexFixerKit
import SwiftUI

/// Library Stats: what is in the library, from insights.json (read-only).
struct LibraryStatsView: View {
    @Environment(AppModel.self) private var model
    let store: LibraryToolsStore

    var body: some View {
        Group {
            if let ins = store.insights, store.insightsReportDir == model.report?.reportDir {
                StatsContent(store: store, ins: ins, root: model.report?.root ?? ins.root)
            } else {
                switch store.insightsPhase {
                case .failed(let message):
                    VStack(spacing: 12) {
                        EmptyStateView(symbol: "chart.bar.xaxis", title: String(localized: "No stats yet"), message: message)
                        if let dir = model.report?.reportDir {
                            Button("Try Again") { store.refreshInsights(reportDir: dir) }
                        }
                    }
                default:
                    VStack(spacing: 10) {
                        ProgressView()
                        Text("Working out your library stats…").foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        }
        .task(id: model.report?.reportDir) {
            if let dir = model.report?.reportDir, model.report?.type == .movies { store.ensureInsights(reportDir: dir) }
        }
    }
}

private struct StatsContent: View {
    let store: LibraryToolsStore
    let ins: LibraryInsights
    let root: String

    private let chartGrid = [GridItem(.adaptive(minimum: 300, maximum: 520), spacing: 14)]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                totals
                highlights
                LazyVGrid(columns: chartGrid, alignment: .leading, spacing: 14) {
                    BucketChart(title: String(localized: "Video formats"), buckets: ins.codecs, color: .blue,
                                note: String(localized: "HEVC (H.265) and AV1 need about half the space of H.264 for the same picture."))
                    BucketChart(title: String(localized: "Sound"), buckets: ins.audio, color: .teal, note: nil)
                    DecadeChart(buckets: ins.decades)
                    if ins.totals.hdrCopies > 0 {
                        BucketChart(title: String(localized: "HDR formats"), buckets: ins.hdr, color: .purple, note: nil)
                    }
                }
                biggest
                spaceHogs
                if !ins.upgradeCandidates.isEmpty { upgrades }
                if !ins.probed {
                    Label("These numbers come from the file names: the scan did not check the videos.", systemImage: "info.circle")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            .padding(22)
        }
    }

    private var totals: some View {
        let t = ins.totals
        return HStack(spacing: 28) {
            fact("\(t.movies.formatted())", t.movies == 1 ? String(localized: "movie") : String(localized: "movies"))
            fact("\(t.copies.formatted())", t.copies == 1 ? String(localized: "copy on disk") : String(localized: "copies on disk"))
            fact(Format.bytes(t.videoBytes), String(localized: "of video"))
            if t.runtimeHours > 0 { fact("\(Int(t.runtimeHours.rounded()).formatted()) h", String(localized: "to watch it all")) }
            Spacer()
        }
    }

    private func fact(_ value: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(value).font(.system(size: 24, weight: .bold, design: .rounded)).monospacedDigit()
            Text(label).font(.callout).foregroundStyle(.secondary)
        }
    }

    private var highlights: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Highlights").font(.title3.weight(.semibold))
            if ins.highlights.isEmpty {
                Text("Nothing stands out.").foregroundStyle(.secondary)
            }
            ForEach(Array(ins.highlights.enumerated()), id: \.offset) { _, line in
                Label { Text(line).fixedSize(horizontal: false, vertical: true) } icon: {
                    Image(systemName: "sparkle").foregroundStyle(.yellow)
                }
                .font(.callout)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .cardBackground()
    }

    private var biggest: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionTitle(title: String(localized: "Biggest files"), count: nil, subtitle: String(localized: "The \(String(min(15, ins.biggest.count))) largest movie files"))
            ForEach(ins.biggest.prefix(15)) { c in
                CopyRow(copy: c, trailing: Format.bytes(c.sizeBytes), detail: copyDetail(c)) {
                    store.reveal(c.unitId, root: root)
                }
                if c.id != ins.biggest.prefix(15).last?.id { Divider() }
            }
        }
        .cardBackground()
    }

    private var spaceHogs: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionTitle(title: String(localized: "Space hogs (could be re-encoded or replaced)"), count: ins.totals.spaceHogs,
                         subtitle: ins.spaceHogs.isEmpty
                            ? String(localized: "No file is much bigger than others of the same quality.")
                            : String(localized: "These use at least twice the usual space for their quality. Together about \(Format.bytes(ins.totals.spaceHogsExtraBytes)) more than a typical copy would."))
            ForEach(ins.spaceHogs) { h in
                CopyRow(copy: h.copy, trailing: "+" + Format.bytes(h.extraBytes),
                        detail: hogDetail(h)) { store.reveal(h.copy.unitId, root: root) }
                if h.id != ins.spaceHogs.last?.id { Divider() }
            }
        }
        .cardBackground()
    }

    private var upgrades: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionTitle(title: String(localized: "Worth upgrading"), count: ins.totals.upgradeCandidates,
                         subtitle: String(localized: "Movies whose best copy is below 1080p"))
            ForEach(ins.upgradeCandidates.prefix(20)) { u in
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(u.displayTitle).font(.callout.weight(.medium))
                        Text(u.reason).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Pill(text: u.quality, color: resolutionColor(u.quality))
                    Button("Reveal") { store.reveal(u.unitId, root: root) }.controlSize(.small)
                }
            }
        }
        .cardBackground()
    }

    private func copyDetail(_ c: InsightCopy) -> String {
        var parts = [c.quality]
        if let m = c.runtimeMin { parts.append("\(m) min") }
        if let b = c.bitrateMbps { parts.append(String(format: "%.1f Mbps", b)) }
        return parts.joined(separator: " · ")
    }

    private func hogDetail(_ h: SpaceHog) -> String {
        var parts = [h.copy.quality, Format.bytes(h.copy.sizeBytes)]
        if let r = h.ratio { parts.append(String(localized: "\(String(format: "%.1f", r))× the usual bit rate")) }
        return parts.joined(separator: " · ")
    }
}

/// One file row: title, detail, a number on the right and Reveal in Finder.
private struct CopyRow: View {
    let copy: InsightCopy
    let trailing: String
    let detail: String
    let reveal: () -> Void

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(copy.displayTitle).font(.callout.weight(.medium)).lineLimit(1)
                Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                Text(copy.unitId).font(.caption2).foregroundStyle(.tertiary).lineLimit(1).truncationMode(.middle)
            }
            Spacer(minLength: 8)
            Text(trailing).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            Button {
                reveal()
            } label: {
                Label("Reveal in Finder", systemImage: "magnifyingglass")
            }
            .labelStyle(.iconOnly)
            .help("Reveal in Finder")
            .controlSize(.small)
        }
        .contextMenu { Button("Reveal in Finder", action: reveal) }
    }
}

/// Horizontal bars of one breakdown (empty buckets left out).
private struct BucketChart: View {
    let title: String
    let buckets: [InsightBucket]
    let color: Color
    let note: String?

    var body: some View {
        let shown = LibraryInsights.nonEmpty(buckets)
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.headline)
            if shown.isEmpty {
                Text("Nothing to show.").foregroundStyle(.secondary)
            } else {
                Chart(shown) { b in
                    BarMark(x: .value("Files", b.count), y: .value("Kind", b.label))
                        .foregroundStyle(color.gradient)
                        .cornerRadius(3)
                        .annotation(position: .trailing) {
                            Text("\(b.count.formatted()) · \(Int(b.percent.rounded()))%")
                                .font(.caption2).foregroundStyle(.secondary)
                        }
                }
                .chartXAxis(.hidden)
                .frame(height: CGFloat(max(1, shown.count)) * 30 + 10)
            }
            if let note { Text(note).font(.caption).foregroundStyle(.secondary) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .cardBackground()
    }
}

/// Movies per decade.
private struct DecadeChart: View {
    let buckets: [InsightBucket]

    var body: some View {
        let shown = buckets.filter { $0.count > 0 || $0.decade != nil }
        VStack(alignment: .leading, spacing: 10) {
            Text("Movies by decade").font(.headline)
            if LibraryInsights.nonEmpty(shown).isEmpty {
                Text("No years are known.").foregroundStyle(.secondary)
            } else {
                Chart(shown) { b in
                    BarMark(x: .value("Decade", b.label), y: .value("Movies", b.count))
                        .foregroundStyle(Color.orange.gradient)
                        .cornerRadius(3)
                }
                .frame(height: 170)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .cardBackground()
    }
}
