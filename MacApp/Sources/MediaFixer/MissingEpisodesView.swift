import AppKit
import PlexFixerKit
import SwiftUI

/// "Which episodes am I missing?": aired episodes that are not in the library, from
/// TVmaze's free episode lists (no account, no key). Read-only: nothing in the library
/// is changed.
struct MissingEpisodesView: View {
    @Environment(AppModel.self) private var model
    @Bindable var store: TVFeatureStore
    @AppStorage(SettingsKey.online) private var onlineLookup = false
    @AppStorage("tv.includeSpecials") private var includeSpecials = false
    @State private var copied = false

    var body: some View {
        content
            .onAppear { store.sync(with: model) }
            .onChange(of: model.report?.id) { store.sync(with: model) }
    }

    @ViewBuilder private var content: some View {
        if !onlineLookup {
            EmptyStateView(symbol: "network.slash", title: String(localized: "Online lookup is off"),
                           message: String(localized: "Media Fixer finds missing episodes by comparing your shows with TVmaze's free episode lists. Turn on online lookup in Settings to check. Only show names (and any show ID numbers already in your folders) are sent; nothing in your library is changed."))
                .overlay(alignment: .bottom) { SettingsLink { Text("Open Settings…") }.padding(.bottom, 40) }
        } else if let report = store.missing {
            ReportList(report: report, store: store, includeSpecials: includeSpecials, copied: $copied,
                       checkAgain: check)
        } else if case .running(let done, let total, let message) = store.missingState {
            progress(done: done, total: total, message: message)
        } else {
            VStack(spacing: 14) {
                EmptyStateView(symbol: "list.bullet.rectangle", title: String(localized: "Which episodes are missing?"),
                               message: emptyMessage)
                    .frame(maxHeight: 260)
                if case .failed(let why) = store.missingState {
                    Banner(symbol: "exclamationmark.triangle.fill", text: why, tint: .orange)
                        .frame(maxWidth: 560)
                }
                Button("Check for Missing Episodes", action: check)
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                    .disabled(store.reportDir == nil)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(22)
        }
    }

    private var emptyMessage: String {
        var text = String(localized: "Media Fixer compares your episodes with TVmaze's free episode lists and lists the ones that have aired but are not in your library. Nothing in your library is changed.")
        if !store.scanWasOnline {
            text += "\n\n" + String(localized: "This scan was made without online lookup, so shows are matched by name only. Matches get better with online lookup on: scan the TV folder again to use it.")
        }
        return text
    }

    private func check() {
        store.sync(with: model)
        store.checkMissingEpisodes(includeSpecials: includeSpecials)
    }

    private func progress(done: Int, total: Int, message: String) -> some View {
        VStack(spacing: 14) {
            if total > 0 {
                ProgressView(value: Double(done), total: Double(max(total, 1))).frame(maxWidth: 360)
                Text("\(done.formatted()) of \(total.formatted()) shows").font(.caption).foregroundStyle(.secondary)
            } else {
                ProgressView()
            }
            Text(message).font(.callout)
            Button("Stop") { store.cancelMissingCheck() }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

private struct ReportList: View {
    @Environment(AppModel.self) private var model
    let report: MissingEpisodesReport
    @Bindable var store: TVFeatureStore
    let includeSpecials: Bool
    @Binding var copied: Bool
    let checkAgain: () -> Void

    var body: some View {
        // Section-scoped rows: one show can be in several sections of this one List, and
        // a shared id made SwiftUI reuse the first section's row in the others.
        let incomplete = report.rows(in: .missing).filter(matches)
        let upcoming = report.rows(in: .upcoming).filter(matches)
        let misnumbered = report.rows(in: .misnumbered).filter(matches)
        let notSure = report.rows(in: .notSure).filter(matches)
        VStack(spacing: 0) {
            header
            Divider()
            List {
                if let problem = store.missingProblem {
                    Banner(symbol: "wifi.exclamationmark", text: problem, tint: .orange)
                        .listRowSeparator(.hidden)
                }
                if !store.scanWasOnline {
                    Banner(symbol: "info.circle", text: String(localized: "This scan was made without online lookup. Matches get better with online lookup on: scan the TV folder again to use it."), tint: .blue)
                        .listRowSeparator(.hidden)
                }
                if report.includeSpecials != includeSpecials {
                    Banner(symbol: "arrow.clockwise", text: includeSpecials
                           ? String(localized: "Specials are now counted. Check again to include them.")
                           : String(localized: "Specials are no longer counted. Check again to leave them out."), tint: .blue,
                           buttonTitle: String(localized: "Check Again"), action: checkAgain)
                        .listRowSeparator(.hidden)
                }
                if incomplete.isEmpty {
                    Label(report.summary.matched > 0 ? "You have every episode that has aired." : "No show could be checked.",
                          systemImage: report.summary.matched > 0 ? "checkmark.seal.fill" : "questionmark.circle")
                        .font(.callout.weight(.medium))
                        .foregroundStyle(report.summary.matched > 0 ? .green : .secondary)
                } else {
                    Section("Missing episodes") {
                        ForEach(incomplete) { row in ShowMissingGroup(row: row) }
                    }
                }
                if !upcoming.isEmpty {
                    Section("Not aired yet") {
                        ForEach(upcoming) { row in
                            DisclosureGroup {
                                ForEach(scoped(row.show.upcoming, in: row), id: \.id) { e in EpisodeLine(episode: e.item) }
                            } label: {
                                ShowLabel(show: row.show, detail: row.detail, tint: .blue)
                            }
                        }
                    }
                }
                if !misnumbered.isEmpty {
                    Section("Possible misnumbering") {
                        Text("TVmaze does not know these season or episode numbers. The file may be numbered differently from TVmaze's list.")
                            .font(.caption).foregroundStyle(.secondary)
                        ForEach(misnumbered) { row in
                            DisclosureGroup {
                                ForEach(scoped(row.show.unknownPresent, in: row), id: \.id) { e in
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(e.item.code).font(.callout.monospaced().weight(.semibold))
                                        ForEach(e.item.files, id: \.self) { f in PathText(path: f, font: .caption) }
                                    }
                                    .padding(.vertical, 2)
                                }
                            } label: {
                                ShowLabel(show: row.show, detail: row.detail, tint: .orange)
                            }
                        }
                    }
                }
                if !notSure.isEmpty {
                    Section("Not sure") {
                        ForEach(notSure) { row in
                            VStack(alignment: .leading, spacing: 3) {
                                HStack {
                                    Image(systemName: "questionmark.circle").foregroundStyle(.orange)
                                    Text(row.show.displayTitle).font(.headline)
                                }
                                Text(row.detail).font(.caption).foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            .padding(.vertical, 3)
                        }
                    }
                }
                Section {
                    Text(report.credit).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
            .listStyle(.inset)
        }
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(report.summary.missingAired == 0 ? "No missing episodes"
                     : report.summary.missingAired == 1 ? "1 missing episode"
                     : "\(report.summary.missingAired.formatted()) missing episodes")
                    .font(.title2.weight(.bold))
                Text(subtitle).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if case .running(let done, let total, _) = store.missingState {
                ProgressView().controlSize(.small)
                if total > 0 { Text("\(done)/\(total)").font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
            }
            Button(copied ? "Copied" : "Copy List") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(report.plainTextList(), forType: .string)
                copied = true
            }
            .disabled(report.incompleteShows.isEmpty)
            Button("Check Again", action: checkAgain)
                .disabled(store.isCheckingMissing)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    private var subtitle: String {
        let s = report.summary
        var parts = [String(localized: "\(s.matched.formatted()) of \(s.shows.formatted()) shows checked")]
        if s.incompleteShows > 0 { parts.append(String(localized: "\(s.incompleteShows.formatted()) with gaps")) }
        if !report.today.isEmpty { parts.append(String(localized: "aired by \(report.today)")) }
        if report.includeSpecials { parts.append(String(localized: "specials counted")) }
        return parts.joined(separator: " · ")
    }

    private func matches(_ row: MissingEpisodesRow) -> Bool {
        SearchKey.matches(SearchKey.make([row.show.title, row.show.tvmazeName ?? ""]), query: model.search)
    }
}

private struct ShowMissingGroup: View {
    let row: MissingEpisodesRow
    private var show: MissingEpisodesShow { row.show }

    var body: some View {
        DisclosureGroup {
            ForEach(scoped(show.seasonsWithGaps, in: row), id: \.id) { s in
                let season = s.item
                DisclosureGroup {
                    ForEach(scoped(season.missing, in: row, prefix: "s\(season.season)"), id: \.id) { e in EpisodeLine(episode: e.item) }
                } label: {
                    HStack {
                        Text(season.label).font(.callout.weight(.semibold))
                        Text(season.notInLibrary
                             ? "none of \(season.totalAired.formatted()) aired episodes"
                             : "\(season.missing.count.formatted()) of \(season.totalAired.formatted()) missing")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        } label: {
            ShowLabel(show: show, detail: row.detail, tint: .orange)
        }
    }
}

private struct ShowLabel: View {
    let show: MissingEpisodesShow
    let detail: String
    let tint: Color

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "tv").foregroundStyle(tint)
            VStack(alignment: .leading, spacing: 2) {
                Text(show.displayTitle).font(.headline)
                if let name = show.tvmazeName, name != show.title {
                    Text("On TVmaze: \(name)").font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
            Text(detail).font(.caption).foregroundStyle(.secondary)
        }
    }
}

private struct EpisodeLine: View {
    let episode: MissingEpisode

    var body: some View {
        HStack(spacing: 10) {
            Text(episode.code).font(.callout.monospaced().weight(.semibold)).frame(width: 80, alignment: .leading)
            Text(episode.title ?? String(localized: "Untitled")).font(.callout)
            Spacer()
            if let d = episode.airdate { Text(d).font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
        }
        .padding(.vertical, 1)
    }
}

/// Nested rows (seasons, episodes, files) with ids scoped to their section row, so no
/// two rows anywhere in the List share an id (the same episode can be listed under a
/// season and under "Not aired yet", and every show has a "Season 1").
private func scoped<T: Identifiable>(_ items: [T], in row: MissingEpisodesRow,
                                     prefix: String = "") -> [(id: String, item: T)] {
    items.map { (id: row.childID("\(prefix)|\($0.id)"), item: $0) }
}
