import PlexFixerKit
import SwiftUI

struct TVOverviewView: View {
    @Environment(AppModel.self) private var model
    let index: TVIndex
    private let grid = [GridItem(.adaptive(minimum: 200, maximum: 320), spacing: 14)]

    var body: some View {
        let plan = index.plan
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(index.shows.count.formatted()) shows · \(plan.episodeCount.formatted()) episodes").font(.title.weight(.bold))
                    Text(plan.root).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                }
                LazyVGrid(columns: grid, spacing: 14) {
                    StatCard(title: String(localized: "Episodes to rename"), value: plan.changedCount.formatted(),
                             detail: String(localized: "Standard TV naming: Show (Year)/Season 01/…"), symbol: "character.cursor.ibeam",
                             tint: .blue, action: plan.changedCount == 0 ? nil : { model.section = .tvShows })
                    StatCard(title: String(localized: "Duplicate episodes"), value: plan.duplicates.count.formatted(),
                             detail: String(localized: "The same episode more than once"), symbol: "square.on.square", tint: .orange, action: plan.duplicates.isEmpty ? nil : { model.section = .duplicates })
                    StatCard(title: String(localized: "Space you can free"), value: Format.bytes(index.holdBytes),
                             detail: String(localized: "\(index.holdCount.formatted()) items to the holding folder"), symbol: "externaldrive.badge.minus",
                             tint: .green, action: index.holdCount == 0 ? nil : { model.section = .cleanup })
                    StatCard(title: String(localized: "Not episodes"), value: (plan.notEpisodes.count + plan.junk.count).formatted(),
                             detail: String(localized: "Junk and files that are not episodes"), symbol: "sparkles", tint: .pink,
                             action: (plan.notEpisodes.count + plan.junk.count) == 0 ? nil : { model.section = .cleanup })
                    if index.reviewCount > 0 {
                        StatCard(title: String(localized: "Need a look"), value: index.reviewCount.formatted(),
                                 detail: String(localized: "Never changed automatically. Click to check and approve them."),
                                 symbol: "eye", tint: .orange, action: { model.section = .attention })
                    }
                }
            }
            .padding(22)
        }
        .onAppear { TVFeatureStore.shared.sync(with: model) }
    }
}

struct TVShowsView: View {
    @Environment(AppModel.self) private var model
    let index: TVIndex
    @AppStorage("tv.onlyChanges") private var onlyChanges = true
    @State private var sel: Set<String> = []

    var body: some View {
        let shows = index.shows.filter { s in
            SearchKey.matches(index.searchKeys[s.id] ?? "", query: model.search) && (!onlyChanges || s.changedCount > 0)
        }
        VStack(spacing: 0) {
            HStack {
                Toggle("Only show changes", isOn: $onlyChanges).toggleStyle(.switch).controlSize(.small)
                Spacer()
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
            Divider()
            if shows.isEmpty {
                EmptyStateView(symbol: "tv", title: model.search.isEmpty ? String(localized: "Every episode is already tidy") : String(localized: "No matches"),
                               message: model.search.isEmpty ? String(localized: "No episode needs a new name.") : String(localized: "No show matches “\(model.search)”."))
            } else {
                List(selection: $sel) {
                    ForEach(shows) { show in
                        DisclosureGroup {
                            ForEach(show.seasons) { season in
                                DisclosureGroup {
                                    ForEach(season.episodes.filter { !onlyChanges || $0.changed || $0.action != "keep" }) { ep in
                                        EpisodeRow(episode: ep).tag(ep.current)
                                    }
                                } label: {
                                    HStack {
                                        Text(season.label).font(.callout.weight(.semibold))
                                        Text("\(season.episodes.count) episodes").font(.caption).foregroundStyle(.secondary)
                                    }
                                }
                            }
                        } label: {
                            HStack(spacing: 10) {
                                Image(systemName: "tv").foregroundStyle(Color.accentColor)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(show.displayTitle).font(.headline)
                                    Text(show.currentPlaces + "  →  " + show.targetFolder + "/")
                                        .font(.caption.monospaced())
                                        .foregroundStyle(.secondary)
                                        .lineLimit(1)
                                }
                                Spacer()
                                Text("\(show.changedCount.formatted()) of \(show.episodeCount.formatted()) episodes get new names")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                .listStyle(.inset)
                .fileSelection(sel, visible: Set(shows.flatMap { $0.seasons.flatMap { $0.episodes.filter { !onlyChanges || $0.changed || $0.action != "keep" }.map(\.current) } }))
            }
        }
        .onAppear { TVFeatureStore.shared.sync(with: model) }
        .onChange(of: model.report?.id) { TVFeatureStore.shared.sync(with: model) }
    }
}

private struct EpisodeRow: View {
    @Environment(AppModel.self) private var model
    let episode: TVEpisode
    private var store: TVFeatureStore { TVFeatureStore.shared }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            if episode.changed && episode.automatic {
                IncludeToggle(isOn: Binding(
                    get: { !model.selections.leaveAlone.contains(episode.id) },
                    set: { on in
                        if on { model.selections.leaveAlone.remove(episode.id) } else { model.selections.leaveAlone.insert(episode.id) }
                    }), help: String(localized: "Checked: this episode gets its new name. Uncheck it to leave it as it is."),
                    label: String(localized: "Rename \((episode.current as NSString).lastPathComponent)"))
            } else if store.reviewKeys.contains(episode.id) {
                IncludeToggle(isOn: store.binding(for: episode.id),
                              help: episode.reason.isEmpty
                                ? String(localized: "Needs a look: never changed automatically. Check it to approve it.")
                                : String(localized: "Needs a look: never changed automatically. Check it to approve it (\(episode.reason))."))
                ActionBadge(action: "review")
            } else if episode.status == "review" {
                ActionBadge(action: "review").help("Needs a look: never changed automatically")
            }
            Text(episode.code).font(.callout.monospaced().weight(.semibold)).frame(width: 90, alignment: .leading)
            VStack(alignment: .leading, spacing: 3) {
                if let t = episode.title, !t.isEmpty { Text(t).font(.callout.weight(.medium)) }
                BeforeAfter(before: episode.current, after: episode.target)
                if !episode.reason.isEmpty {
                    Text(episode.reason).font(.caption)
                        .foregroundStyle(store.reviewKeys.contains(episode.id) && !store.isApproved(episode.id) ? AnyShapeStyle(.orange) : AnyShapeStyle(.secondary))
                }
            }
            Spacer()
            if episode.action != "keep" { ActionBadge(action: episode.action) }
            if let tier = episode.tierLabel { Pill(text: tier, color: resolutionColor(tier)) }
            Text(Format.bytes(episode.sizeBytes)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
        .removedStyle(episode.current, model: model)
    }
}

struct TVDuplicatesView: View {
    @Environment(AppModel.self) private var model
    let index: TVIndex
    @State private var sel: Set<String> = []

    var body: some View {
        let dups = index.plan.duplicates.filter { SearchKey.matches(SearchKey.make($0.title), query: model.search) }
        if index.plan.duplicates.isEmpty {
            EmptyStateView(symbol: "checkmark.circle", title: String(localized: "No duplicate episodes"), message: String(localized: "Every episode is there only once."))
        } else {
            List(selection: $sel) {
              ForEach(dups) { d in
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text(d.title).font(.headline)
                        if d.status != "auto" { Pill(text: String(localized: "needs a look"), color: .orange) }
                    }
                    ForEach(d.members, id: \.id) { m in
                        HStack(alignment: .top, spacing: 10) {
                            ActionBadge(action: m.action == "remove" && model.selections.keptCopies.contains(m.id) ? "keep" : m.action)
                            if m.action == "remove" && d.status == "auto" {
                                IncludeToggle(isOn: Binding(
                                    get: { !model.selections.keptCopies.contains(m.id) },
                                    set: { on in
                                        if on { model.selections.keptCopies.remove(m.id) } else { model.selections.keptCopies.insert(m.id) }
                                    }), help: String(localized: "Ticked: this copy goes to the holding folder. Untick to keep it."))
                            }
                            if let t = m.tierLabel { Pill(text: t, color: resolutionColor(t), filled: true) }
                            VStack(alignment: .leading, spacing: 2) {
                                PathText(path: m.id, font: .callout)
                                Text(m.reason).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text(Format.bytes(m.sizeBytes)).font(.callout.monospacedDigit())
                        }
                        .tag(m.id)
                        .removedStyle(m.id, model: model)
                    }
                }
                .padding(.vertical, 6)
              }
            }
            .listStyle(.inset)
            .fileSelection(sel)
        }
    }
}

struct TVCleanupView: View {
    @Environment(AppModel.self) private var model
    let index: TVIndex
    @State private var sel: Set<String> = []

    var body: some View {
        let plan = index.plan
        let holds = plan.operations.filter { $0.op == "to_holding" }
        if holds.isEmpty && plan.junk.isEmpty && plan.notEpisodes.isEmpty {
            EmptyStateView(symbol: "sparkles", title: String(localized: "Nothing to clean up"), message: String(localized: "No junk or stray files were found."))
        } else {
            List(selection: $sel) {
                if !holds.isEmpty {
                    Section("Goes to the holding folder") {
                        ForEach(holds, id: \.index) { op in
                            HStack(alignment: .top) {
                                if op.status == "auto", let s = op.src, !s.isEmpty {
                                    IncludeToggle(isOn: Binding(
                                        get: { !model.selections.skippedCleanup.contains(s) },
                                        set: { on in
                                            if on { model.selections.skippedCleanup.remove(s) } else { model.selections.skippedCleanup.insert(s) }
                                        }), help: String(localized: "Checked: moved to the holding folder."),
                                        label: String(localized: "Move \((s as NSString).lastPathComponent) to the holding folder"))
                                } else {
                                    ActionBadge(action: "review")
                                }
                                VStack(alignment: .leading, spacing: 2) {
                                    PathText(path: op.src ?? "", font: .callout)
                                    Text(op.reason).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                Text(Format.bytes(op.sizeBytes)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                            }
                            .tagIfPresent(op.src)
                        }
                    }
                }
                if !plan.junk.isEmpty {
                    Section("Junk") {
                        ForEach(plan.junk) { j in
                            VStack(alignment: .leading) {
                                PathText(path: j.relpath, font: .callout)
                                if !j.reason.isEmpty { Text(j.reason).font(.caption).foregroundStyle(.secondary) }
                            }
                            .tag(j.relpath)
                        }
                    }
                }
                if !plan.notEpisodes.isEmpty {
                    Section("Not episodes (left alone)") {
                        ForEach(plan.notEpisodes) { j in
                            VStack(alignment: .leading) {
                                PathText(path: j.relpath, font: .callout)
                                if !j.reason.isEmpty { Text(j.reason).font(.caption).foregroundStyle(.secondary) }
                            }
                            .tag(j.relpath)
                        }
                    }
                }
            }
            .listStyle(.inset)
            .fileSelection(sel)
        }
    }
}

private extension View {
    /// Tags a list row with its path, or leaves it untagged (not selectable) without one.
    @ViewBuilder func tagIfPresent(_ path: String?) -> some View {
        if let path, !path.isEmpty { self.tag(path) } else { self }
    }
}
