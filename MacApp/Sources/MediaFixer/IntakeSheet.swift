import AppKit
import PlexFixerKit
import SwiftUI

/// "Add New Downloads…": pick the downloads folder, see what would be added
/// (ready / needs your OK / won't be added), compare with the copy already in
/// the library, tick, Apply, and see the outcome (with Undo).
struct IntakeSheet: View {
    @Bindable var store: IntakeStore
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header.padding(22)
            Divider()
            content
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            Divider()
            if let notice = store.notice {
                Label(notice, systemImage: "exclamationmark.triangle.fill")
                    .font(.callout)
                    .foregroundStyle(.orange)
                    .padding(.horizontal, 22)
                    .padding(.top, 8)
            }
            footer.padding(.horizontal, 22).padding(.vertical, 14)
        }
        .frame(minWidth: 760, idealWidth: 820, minHeight: 560, idealHeight: 680)
        .onAppear { store.refreshNewItemCount() }
    }

    // MARK: - Header: the two folders

    private var header: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 14) {
                Image(systemName: "tray.and.arrow.down.fill")
                    .font(.system(size: 28))
                    .foregroundStyle(.white)
                    .frame(width: 54, height: 54)
                    .background(Color.accentColor.gradient, in: RoundedRectangle(cornerRadius: 14))
                VStack(alignment: .leading, spacing: 3) {
                    Text("Add New Downloads").font(.title2.weight(.bold))
                    Text("Finished movie downloads get the same tidy names as the rest of your library.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            folderRow(title: String(localized: "Downloads"), symbol: "arrow.down.circle",
                      path: store.downloadsFolder, placeholder: String(localized: "Choose the folder your downloads arrive in"),
                      badge: store.newItemCount.flatMap { $0 > 0 ? String(localized: "\(String($0)) new") : nil },
                      action: store.chooseDownloadsFolder)
            folderRow(title: String(localized: "Movie library"), symbol: "film.stack",
                      path: store.libraryFolder ?? "", placeholder: String(localized: "Choose your Movies folder"),
                      badge: nil, action: store.chooseLibraryFolder)
        }
    }

    private func folderRow(title: String, symbol: String, path: String, placeholder: String,
                           badge: String?, action: @escaping () -> Void) -> some View {
        HStack(spacing: 10) {
            Label(title, systemImage: symbol)
                .font(.callout.weight(.semibold))
                .frame(width: 130, alignment: .leading)
            if path.isEmpty {
                Text(placeholder).font(.callout).foregroundStyle(.secondary)
            } else {
                PathText(path: path, font: .callout)
            }
            if let badge { Pill(text: badge, color: .accentColor, filled: true) }
            Spacer(minLength: 8)
            Button("Choose…", action: action).disabled(store.isBusy)
        }
    }

    // MARK: - Middle

    @ViewBuilder private var content: some View {
        switch store.phase {
        case .idle:
            EmptyStateView(symbol: "tray.and.arrow.down",
                           title: store.hasDownloadsFolder ? String(localized: "Ready to look") : String(localized: "Choose your downloads folder"),
                           message: String(localized: "Media Fixer looks at the downloads folder (it changes nothing) and shows which movies it would add, and which ones need your OK first."))
        case .scanning, .applying, .undoing:
            working
        case .ready:
            if let plan = store.plan { planView(plan) }
        case .finished:
            outcome
        case .failed(let message):
            VStack(alignment: .leading, spacing: 12) {
                Banner(symbol: "exclamationmark.triangle.fill", text: message, tint: .orange)
                if let log = store.lastLogURL {
                    Button("Show the Log") { NSWorkspace.shared.open(log) }
                }
            }
            .padding(22)
        }
    }

    private var working: some View {
        VStack(spacing: 14) {
            Spacer()
            if let f = store.progressFraction {
                ProgressView(value: f).frame(width: 360)
            } else {
                ProgressView().controlSize(.large)
            }
            Text(store.progressTitle).font(.headline)
            if let m = store.progressMessage {
                Text(m).font(.callout).foregroundStyle(.secondary).lineLimit(2).frame(maxWidth: 480)
            }
            Button("Stop") { store.cancel() }
                .help(store.phase == .scanning ? "Stops looking. Nothing was changed."
                      : "Stops after the movie it is working on; a half-copied movie is put back.")
            Spacer()
        }
        .frame(maxWidth: .infinity)
    }

    private func planView(_ plan: IntakePlan) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if plan.items.isEmpty {
                    EmptyStateView(symbol: "checkmark.circle", title: String(localized: "Nothing new"),
                                   message: String(localized: "There are no finished movie downloads in this folder."))
                        .frame(height: 260)
                }
                if plan.differentDrives {
                    Banner(symbol: "externaldrive.badge.plus",
                           text: String(localized: "Your downloads are on another drive: each movie is copied, checked, and only then is the original moved to that drive's holding folder."),
                           tint: .blue)
                }
                group(plan, .auto, title: String(localized: "Ready to add"),
                      subtitle: String(localized: "New movies. Untick any you don't want."))
                group(plan, .review, title: String(localized: "Needs your OK"),
                      subtitle: String(localized: "Tick the ones you want added. Nothing here is added unless you tick it."))
                group(plan, .blocked, title: String(localized: "Won't be added"),
                      subtitle: String(localized: "These stay in the downloads folder."))
                if !plan.leftInInbox.isEmpty {
                    DisclosureGroup("Not looked at (\(plan.leftInInbox.count))") {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(plan.leftInInbox, id: \.self) { left in
                                HStack {
                                    PathText(path: left.path, font: .caption)
                                    Spacer()
                                    Text(left.reason).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                        .padding(.top, 4)
                    }
                    .font(.callout)
                }
            }
            .padding(22)
        }
    }

    @ViewBuilder
    private func group(_ plan: IntakePlan, _ group: IntakeItem.Group, title: String, subtitle: String) -> some View {
        let items = plan.items(in: group)
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                SectionTitle(title: title, count: items.count, subtitle: subtitle)
                ForEach(items) { item in
                    IntakeItemRow(store: store, item: item, plan: plan)
                }
            }
        }
    }

    // MARK: - Outcome

    private var outcome: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if store.undoDone {
                    Banner(symbol: "arrow.uturn.backward.circle.fill",
                           text: String(localized: "Undone: the downloads are back where they were."), tint: .green)
                } else if let r = store.result {
                    Banner(symbol: r.failed.isEmpty ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                           text: headline(r), tint: r.failed.isEmpty ? .green : .orange)
                    outcomeList(String(localized: "Added"), r.added, symbol: "checkmark.circle", tint: .green) { $0.dst ?? $0.src }
                    outcomeList(String(localized: "Skipped"), r.skipped, symbol: "minus.circle", tint: .secondary) { String(localized: "\($0.src): \($0.why ?? "")") }
                    outcomeList(String(localized: "Not added"), r.failed, symbol: "xmark.circle", tint: .red) { String(localized: "\($0.src): \($0.why ?? "")") }
                    if r.method == "copy" && !r.added.isEmpty {
                        Text("The originals were moved to the holding folder on the downloads drive. Empty it yourself once you are happy.")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                } else {
                    Banner(symbol: "checkmark.circle", text: String(localized: "Finished."), tint: .green)
                }
            }
            .padding(22)
        }
    }

    private func headline(_ r: IntakeResult) -> String {
        let added = r.added.count.formatted()
        var parts = [r.added.count == 1 ? String(localized: "Added 1 movie to your library.")
                     : String(localized: "Added \(added) movies to your library.")]
        if r.interrupted { parts.append(String(localized: "Stopped early.")) }
        if !r.failed.isEmpty { parts.append(String(localized: "\(String(r.failed.count)) could not be added.")) }
        return parts.joined(separator: " ")
    }

    @ViewBuilder
    private func outcomeList(_ title: String, _ entries: [IntakeResult.Entry], symbol: String, tint: Color,
                             text: @escaping (IntakeResult.Entry) -> String) -> some View {
        if !entries.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                SectionTitle(title: title, count: entries.count)
                ForEach(entries) { e in
                    Label(text(e), systemImage: symbol).font(.callout).foregroundStyle(tint == .secondary ? .secondary : .primary)
                }
            }
        }
    }

    // MARK: - Footer

    private var footer: some View {
        HStack(spacing: 12) {
            switch store.phase {
            case .ready:
                let n = store.chosenItems.count
                VStack(alignment: .leading, spacing: 2) {
                    Text(n == 0 ? "Nothing ticked"
                         : n == 1 ? "1 movie to add, \(Format.bytes(store.chosenBytes))"
                         : "\(n.formatted()) movies to add, \(Format.bytes(store.chosenBytes))")
                        .font(.callout.weight(.semibold))
                    Text("Nothing is deleted, and every change can be undone.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Look Again") { store.scan() }.disabled(!store.canScan)
                Button("Close", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(n == 0 ? "Add" : n == 1 ? "Add 1 Movie" : "Add \(n.formatted()) Movies") { store.apply() }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(n == 0 || store.isBusy || store.readOnly || store.isBlocked())
            case .finished:
                if store.resultRunDir != nil {
                    Button("Show Undo Folder") { store.revealRunFolder() }
                    if !store.undoDone, !(store.result?.added.isEmpty ?? true) {
                        Button("Undo") { store.undoLastRun() }.disabled(store.readOnly || store.isBlocked())
                    }
                }
                Spacer()
                Button("Look Again") { store.scan() }.disabled(!store.canScan)
                Button("Done") { dismiss() }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
            case .scanning, .applying, .undoing:
                Spacer()
                Button("Close") { if store.stopForClose() { dismiss() } }
                    .disabled(store.phase != .scanning)
                    .help(store.phase == .scanning ? "Stops looking and closes." : "Wait until the movies have been added.")
            case .idle, .failed:
                Spacer()
                Button("Close", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Look for New Movies") { store.scan() }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(!store.canScan)
            }
        }
    }
}

/// One download: tick, where it goes, why it needs a look, and the copy the library has.
struct IntakeItemRow: View {
    @Bindable var store: IntakeStore
    let item: IntakeItem
    let plan: IntakePlan
    @State private var showFiles = false

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            IncludeToggle(isOn: Binding(get: { store.isChosen(item) }, set: { store.setChosen(item, $0) }),
                          help: item.canMove ? String(localized: "Add this movie") : String(localized: "This one can't be added"))
                .disabled(!item.canMove || store.isBusy)
                .padding(.top, 2)
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Text(item.displayTitle).font(.headline)
                    if let q = item.quality { Pill(text: q, color: resolutionColor(q)) }
                    if let e = item.edition { Pill(text: e, color: .purple) }
                    if let c = item.collection { Pill(text: String(localized: "\(c) series"), color: .teal) }
                    Spacer()
                    Text(Format.bytes(item.sizeBytes)).font(.caption).foregroundStyle(.secondary)
                }
                if item.dst.isEmpty {
                    PathText(path: item.src, font: .callout.monospaced())
                } else {
                    BeforeAfter(before: item.src, after: item.dst)
                }
                if item.group != .auto {
                    ForEach(item.reasons, id: \.self) { reason in
                        Label(reason, systemImage: item.group == .blocked ? "nosign" : "exclamationmark.circle")
                            .font(.callout)
                            .foregroundStyle(item.group == .blocked ? Color.secondary : Color.orange)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                if !item.existing.isEmpty { comparison }
                if let v = item.versions, !v.with.isEmpty { versions(v) }
                if !item.files.isEmpty || !item.leftBehind.isEmpty {
                    DisclosureGroup("Files (\(item.files.count) added, \(item.leftBehind.count) stay)", isExpanded: $showFiles) {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(item.files, id: \.self) { f in
                                Label((f.dst as NSString).lastPathComponent, systemImage: "plus.circle")
                                    .font(.caption.monospaced())
                            }
                            ForEach(item.leftBehind, id: \.self) { lb in
                                Label("\((lb.src as NSString).lastPathComponent): \(lb.reason)", systemImage: "minus.circle")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        .padding(.top, 4)
                    }
                    .font(.caption)
                }
            }
        }
        .cardBackground()
        .opacity(item.canMove ? 1 : 0.75)
        .contextMenu {
            Button("Show Download in Finder") { store.reveal(item.srcAbs) }
            if let e = item.existing.first {
                Button("Show Library Copy in Finder") {
                    store.reveal((plan.library as NSString).appendingPathComponent(e.folder))
                }
            }
        }
    }

    /// The copy the library already has next to this download.
    private var comparison: some View {
        HStack(alignment: .top, spacing: 10) {
            ForEach(item.existing) { e in
                copyCard(title: String(localized: "In your library"), symbol: "building.columns", path: e.folder,
                         quality: e.quality, size: e.sizeBytes, edition: e.edition, tint: .secondary)
            }
            copyCard(title: String(localized: "This download"), symbol: "arrow.down.circle", path: item.src,
                     quality: item.quality, size: item.sizeBytes, edition: item.edition, tint: .accentColor)
        }
    }

    private func copyCard(title: String, symbol: String, path: String, quality: String?, size: Int64,
                          edition: String?, tint: Color) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Label(title, systemImage: symbol).font(.caption.weight(.semibold)).foregroundStyle(tint)
            PathText(path: path, font: .caption)
            HStack(spacing: 6) {
                Pill(text: quality ?? String(localized: "quality unknown"), color: quality.map(resolutionColor) ?? .gray)
                if let edition { Pill(text: edition, color: .purple) }
                Text(Format.bytes(size)).font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(tint.opacity(0.07), in: RoundedRectangle(cornerRadius: 10))
    }

    /// Two downloads of one movie: on its own each gets its own folder; both share one.
    private func versions(_ v: IntakeVersions) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Label("Downloads of this movie", systemImage: "square.on.square").font(.caption.weight(.semibold))
            ForEach(v.copies) { c in
                HStack(spacing: 6) {
                    Image(systemName: c.id == item.id ? "arrowtriangle.right.fill" : "circle")
                        .font(.caption2).foregroundStyle(.secondary)
                    PathText(path: c.src, font: .caption)
                    if let q = c.quality { Pill(text: q, color: resolutionColor(q)) }
                    Text(Format.bytes(c.sizeBytes)).font(.caption).foregroundStyle(.secondary)
                }
            }
            if !v.dst.isEmpty {
                Text("Tick one: it goes into \"\(item.dst)\". Tick both: they share \"\(v.dst)\" as versions.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.blue.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
    }
}
