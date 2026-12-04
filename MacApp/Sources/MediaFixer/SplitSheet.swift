import PlexFixerKit
import SwiftUI

/// "Move TV shows out of my Movies folder": pick the TV folder, preview what would move
/// (with a tick per item; items marked "check" move only when ticked), move them, then
/// offer to scan the TV folder. Every move is a rename on the same drive and can be undone.
struct SplitSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Bindable var store: LibraryToolsStore

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header.padding(20)
            Divider()
            content
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            Divider()
            footer.padding(16)
        }
        .frame(width: 680, height: 560)
        .interactiveDismissDisabled(busy)
    }

    private var busy: Bool { [.scanning, .applying, .undoing].contains(store.splitPhase) }

    private var header: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "tv.and.mediabox")
                .font(.title)
                .foregroundStyle(.indigo)
            VStack(alignment: .leading, spacing: 4) {
                Text("Move TV shows out of my Movies folder").font(.title2.weight(.semibold))
                Text("Plex shows TV episodes in a movie library as broken movies. Media Fixer moves each show folder, season folder or episode (with its subtitles and artwork) into your TV folder. Movies are never touched.")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        switch store.splitPhase {
        case .choosing:
            choose.padding(20)
        case .scanning, .applying, .undoing:
            VStack(spacing: 12) {
                ProgressView()
                Text(store.splitProgress ?? String(localized: "Working…")).foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .preview:
            if let plan = store.splitPlan { preview(plan) }
        case .done:
            done.padding(20)
        case .undone:
            VStack(alignment: .leading, spacing: 10) {
                Label("Everything is back where it was.", systemImage: "arrow.uturn.backward.circle.fill")
                    .font(.title3.weight(.semibold)).foregroundStyle(.green)
                Text("\(store.splitOutcome.putBack.formatted()) items were put back in your movie folder.")
                    .foregroundStyle(.secondary)
            }
            .padding(20)
        case .failed(let message):
            VStack(alignment: .leading, spacing: 12) {
                Label(message, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
                Button("Choose Another TV Folder…") { store.chooseTVFolder() }
            }
            .padding(20)
        }
    }

    private var choose: some View {
        VStack(alignment: .leading, spacing: 14) {
            LabeledContent("Movie folder") {
                PathText(path: (store.splitMovies as NSString).abbreviatingWithTildeInPath)
            }
            LabeledContent("TV folder") {
                HStack {
                    if let tv = store.splitTVFolder {
                        PathText(path: (tv.path as NSString).abbreviatingWithTildeInPath)
                    } else {
                        Text("Not chosen yet").foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(store.splitTVFolder == nil ? "Choose…" : "Change…") { store.chooseTVFolder() }
                }
            }
            if let tv = store.splitTVFolder, !LibraryToolsStore.sameVolume(store.splitMovies, tv) {
                Label("This folder is on a different drive. Pick a TV folder on the same drive as your movies.",
                      systemImage: "externaldrive.badge.xmark")
                    .foregroundStyle(.orange).font(.callout)
            }
            SafetyNote()
        }
    }

    private func preview(_ plan: SplitPlan) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                if plan.items.isEmpty {
                    Label("No TV shows were found in your movie folder. Nothing needs to move.", systemImage: "checkmark.circle.fill")
                        .foregroundStyle(.green)
                } else {
                    let moving = store.splitMovingItems
                    Text("\(moving.count.formatted()) of \(plan.items.count.formatted()) items will move to \((plan.tvDest as NSString).lastPathComponent) · \(Format.bytes(moving.reduce(Int64(0)) { $0 + $1.sizeBytes }))")
                        .font(.callout.weight(.medium))
                }
                Spacer()
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 10)
            if !plan.items.isEmpty {
                List {
                    ForEach(plan.items) { item in
                        SplitItemRow(item: item, tvName: (plan.tvDest as NSString).lastPathComponent, isOn: Binding(
                            get: { store.splitSelection.willMove(item) },
                            set: { store.splitSelection.set(item, move: $0) }))
                    }
                }
                .listStyle(.inset(alternatesRowBackgrounds: true))
            }
            if plan.summary.review > 0 {
                Label("Items marked “check” stay where they are unless you tick them.", systemImage: "hand.raised")
                    .font(.caption).foregroundStyle(.secondary)
                    .padding(.horizontal, 20).padding(.vertical, 8)
            }
        }
    }

    private var done: some View {
        let o = store.splitOutcome
        return VStack(alignment: .leading, spacing: 12) {
            Label(o.moved == 1 ? "Moved 1 item to your TV folder (\(Format.bytes(o.bytes)))"
                  : "Moved \(o.moved.formatted()) items to your TV folder (\(Format.bytes(o.bytes)))",
                  systemImage: "checkmark.circle.fill")
                .font(.title3.weight(.semibold)).foregroundStyle(.green)
            if o.skipped > 0 {
                Text("\(o.skipped.formatted()) stayed where they were.").foregroundStyle(.secondary)
            }
            if o.failed > 0 {
                Text("\(o.failed.formatted()) could not be moved and stayed where they were.").foregroundStyle(.orange)
            }
            Text("Scan the TV folder next, so Media Fixer can tidy the shows for \(MediaTarget.current().serverName). Your movie report is now out of date; scan the movies again when you are done.")
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if o.runDir != nil {
                Text("Changed your mind? “Put Them Back” undoes this. It is also in History & Undo.")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder
    private var footer: some View {
        HStack {
            switch store.splitPhase {
            case .done:
                if store.splitOutcome.runDir != nil {
                    Button("Put Them Back") { store.undoSplit() }
                }
                Spacer()
                Button("Close") { dismiss() }
                Button("Scan TV Shows") { store.scanTVDestination() }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
            case .scanning, .applying, .undoing:
                Spacer()
                Button("Stop") { store.cancelSplit() }
            case .preview:
                Button("Back") { store.splitPhase = .choosing }
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Move \(store.splitMovingItems.count.formatted()) to TV Folder") { store.applySplit() }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(store.splitMovingItems.isEmpty || (store.model?.isBusy ?? false))
            case .choosing, .failed:
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Find TV Shows") { store.scanSplit() }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(store.splitTVFolder == nil || store.splitMovies.isEmpty
                              || !(store.splitTVFolder.map { LibraryToolsStore.sameVolume(store.splitMovies, $0) } ?? false))
            case .undone:
                Spacer()
                Button("Close") { dismiss() }.keyboardShortcut(.defaultAction)
            }
        }
    }
}

private struct SplitItemRow: View {
    let item: SplitItem
    let tvName: String
    @Binding var isOn: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Toggle("", isOn: $isOn)
                .toggleStyle(.checkbox)
                .labelsHidden()
                .help(item.needsReview ? "Tick to move this one too" : "Untick to leave it where it is")
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(item.show.isEmpty ? item.srcRel : item.show).font(.callout.weight(.semibold))
                    Pill(text: item.kindTitle, color: .indigo)
                    if let s = item.seasonText { Pill(text: s, color: .secondary) }
                    if item.needsReview { Pill(text: String(localized: "check"), color: .orange, filled: true) }
                }
                BeforeAfter(before: item.srcRel, after: (tvName.isEmpty ? "TV" : tvName) + "/" + item.dstRel)
                Text(item.reason).font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 6)
            Text(Format.bytes(item.sizeBytes)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
        .padding(.vertical, 3)
    }
}

private struct SafetyNote: View {
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "lock.shield.fill").font(.title2).foregroundStyle(.green)
            VStack(alignment: .leading, spacing: 3) {
                Text("Nothing is copied or deleted.").font(.callout.weight(.semibold))
                Text("Shows are moved (renamed) on the same drive, nothing in the TV folder is overwritten, and you can put everything back.")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.green.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
    }
}

/// The Needs Attention card that opens the split sheet (when the scan left TV episodes alone).
struct SplitEntryCard: View {
    let store: LibraryToolsStore
    let tvItems: Int

    var body: some View {
        Banner(symbol: "tv", text: tvItems == 1 ? String(localized: "1 item looks like TV, not a movie. Plex shows it as a broken movie.")
                   : String(localized: "\(tvItems.formatted()) items look like TV, not movies. Plex shows them as broken movies."),
               tint: .indigo, buttonTitle: String(localized: "Move TV shows to your TV folder…")) { store.openSplit() }
    }
}

extension View {
    /// Attaches the split sheet to a window's view: `.splitSheet(store: tools)`.
    func splitSheet(store: LibraryToolsStore) -> some View {
        modifier(SplitSheetModifier(store: store))
    }
}

private struct SplitSheetModifier: ViewModifier {
    @Bindable var store: LibraryToolsStore
    func body(content: Content) -> some View {
        content.sheet(isPresented: $store.splitSheetShown) { SplitSheet(store: store) }
    }
}
