import AppKit
import PlexFixerKit
import SwiftUI

/// "Here is what will happen" before Clean Up / Rename & Organize / Fix Everything.
struct ConfirmFixSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let kind: FixKind

    /// What the sheet says: only what will happen, then what is left alone.
    struct Content: Equatable {
        var actions: [String] = []
        var leftAlone: [String] = []
        var footnote: String?
        var movesToHolding = false
    }

    var body: some View {
        let c = content
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 14) {
                Image(systemName: symbol)
                    .font(.system(size: 30))
                    .foregroundStyle(.white)
                    .frame(width: 56, height: 56)
                    .background(Color.accentColor.gradient, in: RoundedRectangle(cornerRadius: 14))
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(.title2.weight(.bold))
                    Text(model.report?.root ?? "").font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
            }
            VStack(alignment: .leading, spacing: 8) {
                ForEach(c.actions, id: \.self) { line in
                    Label(line, systemImage: "checkmark.circle.fill")
                        .symbolRenderingMode(.hierarchical)
                        .foregroundStyle(.primary)
                        .font(.callout.weight(.medium))
                        .fixedSize(horizontal: false, vertical: true)
                }
                if c.actions.isEmpty {
                    Label("Nothing to change right now.", systemImage: "checkmark.circle")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            if !c.leftAlone.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Left as they are").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                    ForEach(c.leftAlone, id: \.self) { line in
                        Label(line, systemImage: "minus.circle")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.leading, 2)
            }
            SafetyPromise()
            if c.movesToHolding {
                Text("The holding folder sits next to your library; moved items wait there until you put them back or empty it yourself.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let note = c.footnote {
                Text(note).font(.caption).foregroundStyle(.secondary)
            }
            if model.report?.type == .movies && (kind == .tidy || kind == .fixAll) && model.reportIsStale {
                Banner(symbol: "arrow.clockwise", text: String(localized: "The library changed since this report, so Media Fixer scans it again first."), tint: .orange)
            }
            HStack {
                Button("Show Exactly What Will Happen…") { model.showPreview(kind) }
                    .disabled(model.isBusy || (kind == .tidy && model.reportIsStale))
                    .help("Runs a dry run first. Nothing is changed.")
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(confirmTitle) { model.performFix(kind) }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(model.isBusy)
            }
            if model.job?.kind == .preview {
                HStack { ProgressView().controlSize(.small); Text("Working out exactly what will happen…").font(.callout) }
            }
        }
        .padding(26)
        .frame(width: 600)
    }

    private var symbol: String {
        switch kind {
        case .duplicates: return "square.on.square"
        case .cleanup: return "sparkles"
        case .tidy: return "character.cursor.ibeam"
        case .fixAll: return "wand.and.stars"
        case .artwork: return "photo.badge.arrow.down"
        }
    }

    private var title: String {
        if model.report?.type == .tv { return String(localized: "Fix your TV shows?") }
        switch kind {
        case .duplicates: return String(localized: "Remove duplicate copies?")
        case .cleanup: return String(localized: "Clean up junk files?")
        case .tidy: return String(localized: "Rename & Organize your movies?")
        case .fixAll: return String(localized: "Fix everything?")
        case .artwork: return String(localized: "Download missing artwork?")
        }
    }

    private var confirmTitle: String {
        switch kind {
        case .duplicates: return String(localized: "Remove Duplicates")
        case .cleanup: return String(localized: "Clean Up")
        case .tidy: return String(localized: "Rename & Organize")
        case .fixAll: return String(localized: "Fix Everything")
        case .artwork: return String(localized: "Download Artwork")
        }
    }

    static let rescanNote = String(localized: "Media Fixer checks the library before and after.")

    private var content: Content {
        guard let report = model.report else { return Content() }
        let plural = { (n: Int, one: String, many: String) in n == 1 ? one : many }
        var c = Content()
        if let t = report.tv {
            if t.renameCount > 0 {
                let n = t.renameCount.formatted(), target = MediaTarget.current().title
                c.actions.append(plural(t.renameCount, String(localized: "Rename 1 episode file to clean TV naming (\(target))"),
                                        String(localized: "Rename \(n) episode files to clean TV naming (\(target))")))
            }
            if t.holdCount > 0 {
                let n = t.holdCount.formatted(), size = Format.bytes(t.holdBytes)
                c.actions.append(plural(t.holdCount, String(localized: "Move 1 duplicate and junk item (\(size)) to the holding folder"),
                                        String(localized: "Move \(n) duplicate and junk items (\(size)) to the holding folder")))
                c.movesToHolding = true
            }
            c.footnote = Self.rescanNote
            return c
        }
        guard let m = report.movies else { return c }
        let sel = model.selections
        let dupCopies = m.duplicates.flatMap(\.copies).filter { $0.removable && !sel.keptCopies.contains($0.id) }
        let dupBytes = dupCopies.reduce(Int64(0)) { $0 + $1.sizeBytes }
        let cleanRows = m.cleanupGroups.flatMap(\.rows).filter {
            $0.engineWillMove && !sel.skippedCleanup.contains($0.src) && ["junk", "sample", "leftover"].contains($0.category)
        }
        let cleanBytes = cleanRows.reduce(Int64(0)) { $0 + $1.sizeBytes }
        let renames = m.layout.filter { $0.willRename && !sel.leaveAlone.contains($0.id) }
        let collections = Set(renames.compactMap(\.collection)).count
        let reviewGroups = m.duplicates.filter(\.needsLook).count
        let deselected = m.layout.filter { $0.willRename && sel.leaveAlone.contains($0.id) }.count
        let kept = m.numbers.foldersKeptAsIs

        let dupN = dupCopies.count.formatted(), dupSize = Format.bytes(dupBytes)
        let dupLine = plural(dupCopies.count, String(localized: "Move 1 duplicate copy (\(dupSize))"),
                             String(localized: "Move \(dupN) duplicate copies (\(dupSize))"))
        let cleanN = cleanRows.count.formatted(), cleanSize = Format.bytes(cleanBytes)
        let cleanLine = plural(cleanRows.count, String(localized: "Move 1 junk item (\(cleanSize))"),
                               String(localized: "Move \(cleanN) junk items (\(cleanSize))"))
        let renameN = renames.count.formatted(), collN = collections.formatted()
        let renameMovies = plural(renames.count, String(localized: "Rename 1 movie"), String(localized: "Rename \(renameN) movies"))
        let renameLine = collections > 0
            ? String(localized: "\(renameMovies) into \(plural(collections, String(localized: "1 collection folder"), String(localized: "\(collN) collection folders")))")
            : renameMovies
        let reviewN = reviewGroups.formatted()
        let reviewLine = plural(reviewGroups, String(localized: "1 duplicate that needs a look"),
                                String(localized: "\(reviewN) duplicates that need a look"))
        var nameLines: [String] = []
        if deselected > 0 {
            let d = deselected.formatted()
            nameLines.append(plural(deselected, String(localized: "1 movie you deselected keeps its names"),
                                    String(localized: "\(d) movies you deselected keep their names")))
        }
        if kept > 0 {
            let k = kept.formatted()
            nameLines.append(plural(kept, String(localized: "1 rename held back (see Left alone in Needs Attention)"),
                                    String(localized: "\(k) renames held back (see Left alone in Needs Attention)")))
        }

        switch kind {
        case .duplicates:
            if !dupCopies.isEmpty { c.actions.append(dupLine); c.movesToHolding = true }
            if reviewGroups > 0 { c.leftAlone.append(reviewLine) }
            c.leftAlone.append(String(localized: "Junk, samples and leftovers; no renaming"))
        case .cleanup:
            if !cleanRows.isEmpty { c.actions.append(cleanLine); c.movesToHolding = true }
            c.leftAlone.append(String(localized: "Duplicate copies; no renaming"))
        case .tidy:
            if !renames.isEmpty { c.actions.append(renameLine) }
            c.leftAlone += nameLines
            c.leftAlone.append(String(localized: "Duplicates and junk stay where they are; nothing is downloaded"))
            c.footnote = Self.rescanNote
        case .artwork:
            let a = m.missingArt.count.formatted()
            c.actions.append(plural(m.missingArt.count,
                                    String(localized: "Download missing posters, backgrounds and logos for up to 1 movie into their folders (needs internet)"),
                                    String(localized: "Download missing posters, backgrounds and logos for up to \(a) movies into their folders (needs internet)")))
            c.leftAlone.append(String(localized: "Pictures you already have are never overwritten"))
            c.leftAlone.append(String(localized: "Nothing is moved or renamed"))
        case .fixAll:
            if !dupCopies.isEmpty { c.actions.append(dupLine); c.movesToHolding = true }
            if !cleanRows.isEmpty { c.actions.append(cleanLine); c.movesToHolding = true }
            if !renames.isEmpty { c.actions.append(renameLine) }
            if reviewGroups > 0 { c.leftAlone.append(reviewLine) }
            c.leftAlone += nameLines
            c.leftAlone.append(String(localized: "Artwork is not downloaded (use Download Missing Artwork)"))
            c.footnote = Self.rescanNote
        }
        return c
    }
}

/// The engine's dry run: every item it would move.
struct PreviewSheet: View {
    @Environment(\.dismiss) private var dismiss
    let preview: PreviewSummary
    @State private var query = ""

    var body: some View {
        let items = preview.items.filter { SearchKey.matches(SearchKey.make($0.src, $0.dst ?? "", $0.reason), query: query) }
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Exactly what will happen").font(.title2.weight(.bold))
                    Text("\(preview.items.count.formatted()) items · \(Format.bytes(preview.items.reduce(0) { $0 + $1.sizeBytes })). This was a dry run; nothing was changed.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                TextField("Search", text: $query).textFieldStyle(.roundedBorder).frame(width: 200)
            }
            if preview.items.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(preview.textLines.isEmpty ? "Nothing would be changed." : "What the engine said:").font(.callout)
                    ScrollView {
                        Text(preview.textLines.joined(separator: "\n"))
                            .font(.caption.monospaced())
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .frame(maxHeight: .infinity)
            } else {
                Table(items) {
                    TableColumn("What") { i in PathText(path: i.src, font: .callout) }.width(min: 220, ideal: 320)
                    TableColumn("Goes to") { i in PathText(path: i.dst ?? "", font: .callout) }.width(min: 200, ideal: 300)
                    TableColumn("Why") { i in Text(i.reason).font(.caption).foregroundStyle(.secondary) }.width(min: 160, ideal: 240)
                    TableColumn("Size") { i in Text(i.sizeBytes > 0 ? Format.bytes(i.sizeBytes) : "").font(.caption.monospacedDigit()) }.width(70)
                }
            }
            HStack {
                Spacer()
                Button("Close") { dismiss() }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 940, height: 600)
    }
}

/// What a fix did.
struct OutcomeSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let outcome: OutcomeSummary
    @Bindable private var mediaServer = MediaServerStore.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Image(systemName: outcome.symbol)
                    .font(.system(size: 36))
                    .foregroundStyle(outcome.ok ? Color.green : Color.orange)
                Text(outcome.title).font(.title2.weight(.bold))
            }
            VStack(alignment: .leading, spacing: 6) {
                ForEach(outcome.lines, id: \.self) { Text($0).font(.callout).fixedSize(horizontal: false, vertical: true) }
            }
            if !outcome.details.isEmpty {
                GroupBox("Left where they were") {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 3) {
                            ForEach(outcome.details, id: \.self) { Text($0).font(.caption.monospaced()).textSelection(.enabled) }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 140)
                }
            }
            if mediaServer.isConfigured, let report = model.report, !report.root.isEmpty, !model.readOnly {
                VStack(alignment: .leading, spacing: 6) {
                    Button("Tell \(mediaServer.serverName) to rescan") {
                        let library = URL(fileURLWithPath: report.root)
                        let type = report.type
                        Task { await mediaServer.refreshAfterFix(changedSubpaths: [], library: library, type: type) }
                    }
                    .disabled({ if case .working = mediaServer.refresh { return true }; return false }())
                    RefreshStatus(store: mediaServer)
                }
            }
            HStack {
                if outcome.logURL != nil { Button("Show Details") { model.openLog(outcome.logURL) } }
                if let run = outcome.runDir { Button("Show in Finder") { model.revealHolding(run) } }
                Spacer()
                if outcome.offerRescan && !model.readOnly {
                    Button("Later") { dismiss() }
                    Button("Scan Again Now") { dismiss(); model.startScan() }
                        .buttonStyle(.borderedProminent)
                        .keyboardShortcut(.defaultAction)
                } else {
                    Button("Done") { dismiss() }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                }
            }
        }
        .padding(24)
        .frame(width: 540)
    }
}

struct ConfirmUndoSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let run: HistoryRun

    var body: some View {
        let newer = model.history.prefix { $0.id != run.id }.filter { !$0.undone }
        VStack(alignment: .leading, spacing: 16) {
            Label("Undo this \(run.kindTitle.lowercased())?", systemImage: "arrow.uturn.backward.circle.fill")
                .font(.title2.weight(.bold))
            Group {
                if let date = run.date?.formatted(date: .abbreviated, time: .shortened) {
                    Text("Media Fixer puts back everything this run moved or renamed on \(date). Running undo twice is harmless.")
                } else {
                    Text("Media Fixer puts back everything this run moved or renamed. Running undo twice is harmless.")
                }
            }
                .font(.callout)
                .fixedSize(horizontal: false, vertical: true)
            if !newer.isEmpty {
                Banner(symbol: "exclamationmark.triangle.fill",
                       text: newer.count == 1 ? String(localized: "1 newer change was made after this one. Undo the newest first.")
                           : String(localized: "\(String(newer.count)) newer changes were made after this one. Undo the newest first."),
                       tint: .orange)
            }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Undo") { model.performUndo(run) }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(24)
        .frame(width: 500)
    }
}

/// ffprobe is missing: explain, offer the install command, or scan without it.
struct FFprobeMissingSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let library: String
    let type: LibraryType
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("ffprobe is not installed", systemImage: "film.stack")
                .font(.title2.weight(.bold))
            Text("Media Fixer uses the free program ffprobe (part of ffmpeg) to check the real picture quality of every file, because file names often lie. It's optional: without it, picture quality is guessed from the names, so the advice about which copy to keep is less reliable.")
                .font(.callout)
                .fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 8) {
                Text("To install it:").font(.callout.weight(.semibold))
                Text("1. Install Homebrew from brew.sh (copy the one line from that page into Terminal).").font(.callout)
                HStack(spacing: 8) {
                    Text("2. Then run:").font(.callout)
                    Text("brew install ffmpeg")
                        .font(.callout.monospaced())
                        .padding(.horizontal, 8).padding(.vertical, 4)
                        .background(Color.primary.opacity(0.07), in: RoundedRectangle(cornerRadius: 6))
                        .textSelection(.enabled)
                    Button(copied ? "Copied" : "Copy Install Command") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString("brew install ffmpeg", forType: .string)
                        copied = true
                    }
                    .controlSize(.small)
                }
                Text("3. Come back here and press Check Again.").font(.callout)
                Link("Open brew.sh", destination: URL(string: "https://brew.sh")!).font(.callout)
            }
            .padding(12)
            .background(Color.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 10))
            HStack {
                Button("Cancel", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                Button("Check Again") {
                    Task {
                        await model.checkSetup()
                        if model.ffprobePath != nil {
                            dismiss()
                            model.startScan(folder: library, type: type)
                        }
                    }
                }
                Button("Continue Without It") {
                    dismiss()
                    model.startScan(folder: library, type: type, noProbe: true)
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(24)
        .frame(width: 600)
    }
}
