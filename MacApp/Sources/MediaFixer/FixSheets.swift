import AppKit
import PlexFixerKit
import SwiftUI

/// "Here is what will happen" before Clean Up / Rename & Organize / Fix Everything.
struct ConfirmFixSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let kind: FixKind

    var body: some View {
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
                ForEach(lines, id: \.self) { line in
                    Label(line, systemImage: line.hasPrefix("Won't") ? "minus.circle" : "checkmark.circle")
                        .foregroundStyle(line.hasPrefix("Won't") ? .secondary : .primary)
                        .font(.callout)
                }
            }
            SafetyPromise()
            if model.report?.type == .movies && (kind == .tidy || kind == .fixAll) && model.reportIsStale {
                Banner(symbol: "arrow.clockwise", text: "The library changed since this report, so Media Fixer scans it again first.", tint: .orange)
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
        if model.report?.type == .tv { return "Fix your TV shows?" }
        switch kind {
        case .duplicates: return "Remove duplicate copies?"
        case .cleanup: return "Clean up junk files?"
        case .tidy: return "Rename your movies?"
        case .fixAll: return "Fix everything?"
        case .artwork: return "Download missing artwork?"
        }
    }

    private var confirmTitle: String {
        switch kind {
        case .duplicates: return "Remove Duplicates"
        case .cleanup: return "Clean Up"
        case .tidy: return "Rename Only"
        case .fixAll: return "Fix Everything"
        case .artwork: return "Download Artwork"
        }
    }

    private var lines: [String] {
        guard let report = model.report else { return [] }
        if let t = report.tv {
            return ["Rename \(t.renameCount.formatted()) episode file\(t.renameCount == 1 ? "" : "s") to clean TV naming (\(MediaTarget.current().title)).",
                    "Move \(t.holdCount.formatted()) duplicate and junk item\(t.holdCount == 1 ? "" : "s") (\(Format.bytes(t.holdBytes))) to the holding folder.",
                    "Then scan again to check the result."]
        }
        guard let m = report.movies else { return [] }
        let sel = model.selections
        let dupCopies = m.duplicates.flatMap(\.copies).filter { $0.removable && !sel.keptCopies.contains($0.id) }
        let dupBytes = dupCopies.reduce(Int64(0)) { $0 + $1.sizeBytes }
        let cleanRows = m.cleanupGroups.flatMap(\.rows).filter { $0.engineWillMove && !sel.skippedCleanup.contains($0.src) }
        let cleanRowsOnly = cleanRows.filter { ["junk", "sample", "leftover"].contains($0.category) }
        let cleanOnlyBytes = cleanRowsOnly.reduce(Int64(0)) { $0 + $1.sizeBytes }
        let renames = m.layout.filter { $0.willRename && !sel.leaveAlone.contains($0.id) }
        let collections = Set(renames.compactMap(\.collection)).count
        let reviewGroups = m.duplicates.filter(\.needsLook).count
        var out: [String] = []
        let plural = { (n: Int, one: String, many: String) in n == 1 ? one : many }
        let dupLine = "Move \(dupCopies.count.formatted()) duplicate cop\(plural(dupCopies.count, "y", "ies")) (\(Format.bytes(dupBytes))) to the holding folder."
        let cleanLine = "Move \(cleanRowsOnly.count.formatted()) junk, sample and leftover item\(plural(cleanRowsOnly.count, "", "s")) (\(Format.bytes(cleanOnlyBytes))) to the holding folder."
        let reviewLine = "Leave the \(reviewGroups.formatted()) duplicate\(plural(reviewGroups, "", "s")) that need a look as they are."
        let renameLine = "Give \(renames.count.formatted()) movie\(plural(renames.count, "", "s")) a clean name" + (collections > 0 ? ", with \(collections.formatted()) collection folder\(plural(collections, "", "s"))." : ".")
        let left = m.layout.filter { $0.willRename && sel.leaveAlone.contains($0.id) }.count + m.numbers.foldersKeptAsIs
        let leftLine = "Keep the current names of \(left.formatted()) movie\(plural(left, "", "s")) (unticked by you, or not sure enough)."
        switch kind {
        case .duplicates:
            out.append(dupLine)
            if reviewGroups > 0 { out.append(reviewLine) }
            out.append("Won't touch junk, samples or leftovers, and won't rename anything.")
            out.append("Nothing is deleted. You can undo it from History & Undo.")
        case .cleanup:
            out.append(cleanLine)
            out.append("Won't touch duplicate copies, and won't rename anything.")
            out.append("Nothing is deleted. You can undo it from History & Undo.")
        case .tidy:
            out.append("Only renames. Nothing is moved to holding.")
            out.append(renameLine)
            if left > 0 { out.append(leftLine) }
            out.append("Then scan again to check the result.")
            out.append("Won't remove duplicates or junk, and won't download anything.")
        case .artwork:
            out.append("Download missing posters, backgrounds and logos for up to \(m.missingArt.count.formatted()) movie\(plural(m.missingArt.count, "", "s")), straight into their movie folders (needs internet).")
            out.append("Only adds new picture files. Never overwrites a picture you already have.")
            out.append("Won't move, rename or delete anything. You can undo it from History & Undo.")
        case .fixAll:
            var n = 1
            func step(_ t: String) { out.append("Step \(n): " + t); n += 1 }
            step(dupLine)
            step(cleanLine)
            if reviewGroups > 0 { out.append(reviewLine) }
            step("Scan again, so the names are planned from the library as it is then.")
            step(renameLine)
            if left > 0 { out.append(leftLine) }
            step("Scan again to check the result.")
            out.append("Won't download artwork. Use Download Missing Artwork for that.")
            out.append("Nothing is deleted. Each step can be undone from History & Undo.")
        }
        return out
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
            Text("Media Fixer puts back everything this run moved or renamed\(run.date.map { " on \($0.formatted(date: .abbreviated, time: .shortened))" } ?? ""). Running undo twice is harmless.")
                .font(.callout)
                .fixedSize(horizontal: false, vertical: true)
            if !newer.isEmpty {
                Banner(symbol: "exclamationmark.triangle.fill",
                       text: "\(newer.count) newer change\(newer.count == 1 ? " was" : "s were") made after this one. Undo the newest first.",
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
