import PlexFixerKit
import QuickLook
import SwiftUI

/// The results window: sidebar of sections, detail on the right, fix buttons in the toolbar.
struct ResultsView: View {
    @Environment(AppModel.self) private var model
    @State private var columns = NavigationSplitViewVisibility.all

    var body: some View {
        @Bindable var model = model
        if let report = model.report {
            NavigationSplitView(columnVisibility: $columns) {
                Sidebar(report: report)
                    .navigationSplitViewColumnWidth(min: 220, ideal: 250, max: 320)
            } detail: {
                VStack(spacing: 0) {
                    if hasBanners(report) {
                        banners(report)
                        Divider()
                    }
                    detail(report)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .navigationTitle(model.section.title)
                .navigationSubtitle(report.libraryName)
            }
            .searchable(text: $model.search, placement: .toolbar, prompt: searchPrompt)
            .toolbar { ResultsToolbar(report: report) }
            .quickLookPreview($model.quickLookURL)
            .onChange(of: model.section) { _, _ in model.selectedPaths = [] }
            .alert("Move to Trash?", isPresented: Binding(get: { model.pendingTrash != nil }, set: { if !$0 { model.pendingTrash = nil } }),
                   presenting: model.pendingTrash) { req in
                Button("Move to Trash", role: .destructive) { model.performTrash(req) }
                Button("Cancel", role: .cancel) { model.pendingTrash = nil }
            } message: { req in
                let names = req.names
                let shown = names.prefix(6).joined(separator: "\n")
                Text((names.count == 1 ? String(localized: "This item goes to the Trash. You can put it back from the Trash.")
                      : String(localized: "These \(String(names.count)) items go to the Trash. You can put them back from the Trash."))
                     + "\n\n\(shown)" + (names.count > 6 ? "\n" + String(localized: "…and \(String(names.count - 6)) more") : ""))
            }
        } else {
            EmptyStateView(symbol: "doc.questionmark", title: String(localized: "No report open"), message: String(localized: "Choose a library folder to scan, or open a previous report."))
        }
    }

    private var searchPrompt: String {
        model.report?.type == .tv ? String(localized: "Search shows and episodes") : String(localized: "Search movies")
    }

    /// The "Nothing changes until…" promise shows only on Overview, and only
    /// while nothing has run on this library since the scan.
    private var showsPromise: Bool {
        !model.reportIsStale && model.section == .overview && !model.hasRunsSinceScan
    }

    private func hasBanners(_ report: LoadedReport) -> Bool {
        model.reportIsStale || showsPromise || (!report.libraryReachable && !model.readOnly)
    }

    @ViewBuilder
    private func banners(_ report: LoadedReport) -> some View {
        VStack(spacing: 8) {
            if model.reportIsStale {
                Banner(symbol: "arrow.clockwise.circle.fill",
                       text: String(localized: "Your library changed since this report was made. Scan again to see it as it is now."),
                       tint: .orange, buttonTitle: model.readOnly ? nil : String(localized: "Scan Again")) { model.startScan() }
            } else if showsPromise {
                Banner(symbol: "eye",
                       text: report.type == .tv
                           ? String(localized: "Nothing changes until you press Fix Everything. Everything can be undone.")
                           : String(localized: "Nothing changes until you press a button like Remove Duplicates, Clean Up, Rename & Organize or Fix Everything. Everything can be undone."),
                       tint: .blue)
            }
            if !report.libraryReachable && !model.readOnly {
                Banner(symbol: "externaldrive.badge.exclamationmark",
                       text: String(localized: "The library folder can't be found right now (\(report.root)). Connect the drive to fix things."),
                       tint: .red)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    @ViewBuilder
    private func detail(_ report: LoadedReport) -> some View {
        if let m = report.movies {
            switch model.section {
            case .overview: OverviewView(index: m)
            case .duplicates: DuplicatesView(index: m)
            case .rename: RenameView(index: m)
            case .collections: CollectionsView(index: m)
            case .cleanup: CleanupView(index: m)
            case .quality:
                VStack(spacing: 0) {
                    HealthCheckView(store: model.tools)
                        .padding(.horizontal, 16).padding(.vertical, 10)
                    Divider()
                    QualityView(index: m)
                }
            case .attention:
                let tvItems = LibraryToolsStore.tvItemCount(m)
                VStack(spacing: 0) {
                    if tvItems > 0 {
                        SplitEntryCard(store: model.tools, tvItems: tvItems)
                            .padding(.horizontal, 16).padding(.vertical, 10)
                        Divider()
                    }
                    AttentionView(index: m)
                }
            case .stats: LibraryStatsView(store: model.tools)
            case .history: HistoryView()
            case .tvShows: EmptyStateView(symbol: "tv", title: String(localized: "This is a movie library"), message: String(localized: "Scan a TV Shows folder to see shows here."))
            case .missingEpisodes: EmptyStateView(symbol: "tv", title: String(localized: "This is a movie library"), message: String(localized: "Scan a TV Shows folder to see missing episodes."))
            }
        } else if let tv = report.tv {
            switch model.section {
            case .overview: TVOverviewView(index: tv)
            case .tvShows: TVShowsView(index: tv)
            case .duplicates: TVDuplicatesView(index: tv)
            case .cleanup: TVCleanupView(index: tv)
            case .attention: TVAttentionView(store: .shared)
            case .missingEpisodes: MissingEpisodesView(store: .shared)
            case .history: HistoryView()
            default: TVOverviewView(index: tv)
            }
        }
    }
}

private struct Sidebar: View {
    @Environment(AppModel.self) private var model
    let report: LoadedReport

    var body: some View {
        @Bindable var model = model
        List(selection: Binding(get: { model.section }, set: { if let s = $0 { model.section = s } })) {
            Section {
                ForEach(ResultSection.sections(for: report.type)) { sec in
                    Label(sec.title, systemImage: sec.symbol)
                        .badge(badge(for: sec))
                        .tag(sec)
                }
            } header: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(report.libraryName).font(.headline).foregroundStyle(.primary)
                    Label(MediaTarget.current().headline, systemImage: MediaTarget.current().symbol).font(.caption)
                    if let d = report.createdAt {
                        Text("Scanned \(d.formatted(date: .abbreviated, time: .shortened))").font(.caption)
                    }
                }
                .textCase(nil)
                .padding(.bottom, 4)
            }
        }
        .listStyle(.sidebar)
        .safeAreaInset(edge: .bottom) {
            VStack(alignment: .leading, spacing: 6) {
                Divider()
                Button { model.goHome() } label: { Label("Scan Another Folder", systemImage: "folder.badge.plus") }
                    .buttonStyle(.plain)
                    .foregroundStyle(Color.accentColor)
                    .disabled(model.isBusy)
                if report.reportHTML != nil {
                    Button { model.openFullReport() } label: { Label("Open Full Report", systemImage: "safari") }
                        .buttonStyle(.plain)
                        .foregroundStyle(Color.accentColor)
                }
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 12)
        }
    }

    private func badge(for sec: ResultSection) -> Int {
        if let m = report.movies {
            switch sec {
            case .duplicates: return m.duplicates.count
            case .rename: return m.layout.filter(\.willRename).count
            case .collections: return m.collections.count
            case .cleanup: return model.cleanupRowsToMove(m).count
            case .quality: return m.quality.count
            case .attention: return m.needsLookup.count + m.skipped.count + m.partials.count + m.errors.count + m.leftAlone.count
            default: return 0
            }
        }
        if let t = report.tv {
            switch sec {
            case .tvShows: return t.shows.count
            case .duplicates: return t.plan.duplicates.count
            case .cleanup: return t.plan.junk.count + t.plan.notEpisodes.count
            case .attention: return t.reviewCount
            case .missingEpisodes:
                let store = TVFeatureStore.shared
                return store.reportDir?.standardizedFileURL == report.reportDir.standardizedFileURL
                    ? (store.missing?.summary.missingAired ?? 0) : 0
            default: return 0
            }
        }
        return 0
    }
}

private struct ResultsToolbar: ToolbarContent {
    @Environment(AppModel.self) private var model
    let report: LoadedReport

    var body: some ToolbarContent {
        ToolbarItemGroup(placement: .primaryAction) {
            Button { model.startScan() } label: { Label("Rescan", systemImage: "arrow.clockwise") }
                .labelStyle(.titleAndIcon)
                .help("Scan the library again (⌘R)")
                .disabled(model.isBusy || model.readOnly)
            if report.type == .movies {
                Button { model.requestFix(.cleanup) } label: { Label("Clean Up", systemImage: "sparkles") }
                    .labelStyle(.titleAndIcon)
                    .help(help(.cleanup, String(localized: "Move only junk files, samples and leftovers to the holding folder")))
                    .disabled(model.readiness(for: .cleanup) != .ok)
                Button { model.requestFix(.tidy) } label: { Label("Rename & Organize", systemImage: "character.cursor.ibeam") }
                    .labelStyle(.titleAndIcon)
                    .help(help(.tidy, String(localized: "Only rename and organize. Nothing is moved to holding.")))
                    .disabled(model.readiness(for: .tidy) != .ok)
            }
            Button { model.requestFix(.fixAll) } label: {
                Label("Fix Everything", systemImage: "wand.and.stars")
                    .labelStyle(.titleAndIcon)
            }
            .buttonStyle(.borderedProminent)
            .help(help(.fixAll, String(localized: "Duplicates, junk, then rename and organize, in one go")))
            .disabled(model.readiness(for: .fixAll) != .ok)
            Menu {
                Button("Show Library in Finder") { model.showLibraryInFinder() }
                Button("Show Selected in Finder") { model.revealSelected() }
                    .disabled(model.selectedPaths.isEmpty)
                if report.reportHTML != nil {
                    Button("Open Full Report") { model.openFullReport() }
                }
                Button("Show Report Folder in Finder") { NSWorkspace.shared.activateFileViewerSelecting([report.reportDir]) }
                Divider()
                Button("History & Undo") { model.section = .history }
                SettingsLink { Text("Settings…") }
            } label: {
                Label("More", systemImage: "ellipsis.circle")
            }
            .labelStyle(.titleAndIcon)
        }
    }

    private func help(_ kind: FixKind, _ normal: String) -> String {
        let r = model.readiness(for: kind)
        return r == .ok ? normal : model.readinessHelp(r)
    }
}
