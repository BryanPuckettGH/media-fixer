import PlexFixerKit
import SwiftUI

struct HistoryView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "info.circle").foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Every fix can be put back. After several, undo the newest one first.")
                        .font(.callout)
                    if let line = oldRunsLine {
                        Text(line).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                Button { model.loadHistory() } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                    .disabled(model.historyState == .loading || model.readOnly)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            Divider()
            content
        }
        .onAppear {
            if model.historyState == .idle { model.loadHistory() }
        }
    }

    /// "Holding folder: 84 GB from fixes older than 30 days" (only when there are some).
    private var oldRunsLine: String? {
        guard model.historyState == .loaded else { return nil }
        let old = HoldingTrash.oldRuns(model.history, olderThanDays: 30)
        guard old.count > 0, old.bytes > 0 else { return nil }
        return String(localized: "Holding folder: \(Format.bytes(old.bytes)) from fixes older than 30 days")
    }

    @ViewBuilder
    private var content: some View {
        switch model.historyState {
        case .idle, .loading:
            ProgressView("Looking for past changes…").frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message):
            EmptyStateView(symbol: "clock.badge.exclamationmark", title: String(localized: "History is not available"), message: message)
        case .loaded:
            if model.history.isEmpty {
                EmptyStateView(symbol: "clock", title: String(localized: "No changes yet"),
                               message: String(localized: "When you clean up or rename, each run shows up here with an Undo button."))
            } else {
                List {
                    ForEach(Array(model.history.enumerated()), id: \.element.id) { i, run in
                        HistoryRow(run: run, newest: i == model.history.firstIndex { !$0.undone })
                    }
                }
                .listStyle(.inset)
            }
        }
    }
}

private struct HistoryRow: View {
    @Environment(AppModel.self) private var model
    let run: HistoryRun
    let newest: Bool
    @State private var confirmTrash = false

    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: symbol)
                .font(.title2)
                .foregroundStyle(run.undone ? Color.secondary : Color.accentColor)
                .frame(width: 40, height: 40)
                .background((run.undone ? Color.secondary : Color.accentColor).opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text(run.friendlyTitle).font(.headline)
                    if run.undone { Pill(text: String(localized: "undone"), color: .secondary) }
                    if newest && !run.undone { Pill(text: String(localized: "newest"), color: .blue) }
                }
                Text(dateText).font(.callout).foregroundStyle(.secondary)
                Text(detailText).font(.caption).foregroundStyle(.secondary)
                if let problem = run.problem {
                    Text(problem).font(.caption).foregroundStyle(.secondary)
                }
            }
            .help(run.folderName)
            Spacer()
            Menu {
                Button("Show in Finder") { model.revealHolding(run.runDir) }
                Divider()
                Button("Move to Trash…", role: .destructive) { confirmTrash = true }
                    .disabled(model.isBusy || model.readOnly || !canTrash)
            } label: {
                Image(systemName: "ellipsis.circle")
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .help("Show this fix's folder in the holding folder, or move it to the Trash")
            Button {
                model.requestUndo(run)
            } label: {
                Label(run.undone ? "Undo Again" : "Undo", systemImage: "arrow.uturn.backward")
            }
            .buttonStyle(.borderedProminent)
            .tint(run.undone ? .gray : .accentColor)
            .disabled(model.isBusy || model.readOnly)
            .help(run.undone ? "Already undone. Running it again is harmless." : "Put back everything this run changed")
        }
        .padding(.vertical, 6)
        .confirmationDialog("Move this fix's folder to the Trash?", isPresented: $confirmTrash) {
            Button("Move to Trash", role: .destructive) { moveToTrash() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("You won't be able to undo this fix any more. The folder \"\(run.folderName)\" goes to the Finder Trash, where you can still get it back until you empty the Trash.")
        }
    }

    private var symbol: String {
        switch run.kind {
        case "tidy": return "character.cursor.ibeam"
        case "split": return "rectangle.split.2x1"
        case "intake": return "tray.and.arrow.down"
        case "nfo": return "doc.text"
        case "artwork": return "photo"
        default: return run.isTV ? "tv" : "sparkles"
        }
    }

    private var canTrash: Bool {
        HoldingTrash.isRunFolder(run.runDir, holdingDir: model.report?.holdingDir ?? "")
    }

    private func moveToTrash() {
        guard !model.isBusy, !model.readOnly else { return }
        do {
            try HoldingTrash.trash(runDir: run.runDir, holdingDir: model.report?.holdingDir ?? "")
            model.toast = String(localized: "Moved \"\(run.folderName)\" to the Trash.")
        } catch {
            model.alert = AlertInfo(title: String(localized: "Could not move it to the Trash"),
                                    message: error.localizedDescription)
        }
        model.historyState = .idle
        model.loadHistory()
    }

    private var dateText: String {
        guard let d = run.date else { return run.folderName }
        let age = run.ageText()
        let when = d.formatted(date: .complete, time: .shortened)
        return age.isEmpty ? when : "\(when) · \(age)"
    }

    private var detailText: String {
        var parts: [String] = [run.kindTitle]
        if run.showsSize { parts.append(Format.bytes(run.bytes)) }
        return parts.joined(separator: " · ")
    }
}
