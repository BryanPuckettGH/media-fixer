import PlexFixerKit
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
                    banners(report)
                    Divider()
                    detail(report)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .navigationTitle(model.section.title)
                .navigationSubtitle(report.libraryName)
            }
            .searchable(text: $model.search, placement: .toolbar, prompt: searchPrompt)
            .toolbar { ResultsToolbar(report: report) }
        } else {
            EmptyStateView(symbol: "doc.questionmark", title: "No report open", message: "Choose a library folder to scan, or open a previous report.")
        }
    }

    private var searchPrompt: String {
        model.report?.type == .tv ? "Search shows and episodes" : "Search movies (x men finds X-Men)"
    }

    @ViewBuilder
    private func banners(_ report: LoadedReport) -> some View {
        VStack(spacing: 8) {
            if model.reportIsStale {
                Banner(symbol: "arrow.clockwise.circle.fill",
                       text: "Your library changed since this report was made. Scan again to see it as it is now.",
                       tint: .orange, buttonTitle: model.readOnly ? nil : "Scan Again") { model.startScan() }
            } else {
                Banner(symbol: "eye",
                       text: report.type == .tv
                           ? "Nothing changes until you press Fix Everything. Everything can be undone."
                           : "Nothing changes until you press Clean Up, Rename & Organize or Fix Everything. Everything can be undone.",
                       tint: .blue)
            }
            if !report.libraryReachable && !model.readOnly {
                Banner(symbol: "externaldrive.badge.exclamationmark",
                       text: "The library folder can't be found right now (\(report.root)). Connect the drive to fix things.",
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
            case .quality: QualityView(index: m)
            case .attention: AttentionView(index: m)
            case .history: HistoryView()
            case .tvShows: EmptyStateView(symbol: "tv", title: "This is a movie library", message: "Scan a TV Shows folder to see shows here.")
            }
        } else if let tv = report.tv {
            switch model.section {
            case .overview: TVOverviewView(index: tv)
            case .tvShows: TVShowsView(index: tv)
            case .duplicates: TVDuplicatesView(index: tv)
            case .cleanup: TVCleanupView(index: tv)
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
                Button { model.openFullReport() } label: { Label("Open Full Report", systemImage: "safari") }
                    .buttonStyle(.plain)
                    .foregroundStyle(Color.accentColor)
                    .disabled(report.reportHTML == nil)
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
            case .cleanup: return m.cleanupGroups.reduce(0) { $0 + $1.rows.filter(\.engineWillMove).count }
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
        ToolbarItemGroup(placement: .navigation) {
            Button { model.startScan() } label: { Label("Scan Again", systemImage: "arrow.clockwise") }
                .help("Scan the library again (⌘R)")
                .disabled(model.isBusy || model.readOnly)
        }
        ToolbarItemGroup(placement: .primaryAction) {
            if report.type == .movies {
                Button { model.requestFix(.cleanup) } label: { Label("Clean Up…", systemImage: "sparkles") }
                    .help(help(.cleanup, "Move duplicates, junk and samples to the holding folder"))
                    .disabled(model.readiness(for: .cleanup) != .ok)
                Button { model.requestFix(.tidy) } label: { Label("Rename & Organize…", systemImage: "character.cursor.ibeam") }
                    .help(help(.tidy, "Give every movie a clean name and collection folder"))
                    .disabled(model.readiness(for: .tidy) != .ok)
            }
            Button { model.requestFix(.fixAll) } label: {
                Label("Fix Everything…", systemImage: "wand.and.stars")
                    .labelStyle(.titleAndIcon)
            }
            .buttonStyle(.borderedProminent)
            .help(help(.fixAll, "Clean up, then rename and organize, in one go"))
            .disabled(model.readiness(for: .fixAll) != .ok)
            Menu {
                Button("Open Full Report") { model.openFullReport() }.disabled(report.reportHTML == nil)
                Button("Show Library in Finder") { model.showLibraryInFinder() }
                Button("Show Report Folder in Finder") { NSWorkspace.shared.activateFileViewerSelecting([report.reportDir]) }
                Divider()
                Button("History & Undo") { model.section = .history }
            } label: {
                Label("More", systemImage: "ellipsis.circle")
            }
        }
    }

    private func help(_ kind: FixKind, _ normal: String) -> String {
        let r = model.readiness(for: kind)
        return r == .ok ? normal : model.readinessHelp(r)
    }
}
