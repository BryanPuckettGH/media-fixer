import PlexFixerKit
import SwiftUI

struct HistoryView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "exclamationmark.arrow.circlepath").foregroundStyle(.orange)
                Text("Every clean-up and tidy-up can be put back. After several, undo the newest one first.")
                    .font(.callout)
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

    @ViewBuilder
    private var content: some View {
        switch model.historyState {
        case .idle, .loading:
            ProgressView("Looking for past changes…").frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message):
            EmptyStateView(symbol: "clock.badge.exclamationmark", title: "History is not available", message: message)
        case .loaded:
            if model.history.isEmpty {
                EmptyStateView(symbol: "clock", title: "No changes yet",
                               message: "When you clean up or rename, each run shows up here with an Undo button.")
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

    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: run.kind == "tidy" ? "character.cursor.ibeam" : (run.isTV ? "tv" : "sparkles"))
                .font(.title2)
                .foregroundStyle(run.undone ? Color.secondary : Color.accentColor)
                .frame(width: 40, height: 40)
                .background((run.undone ? Color.secondary : Color.accentColor).opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text(run.kindTitle).font(.headline)
                    if run.undone { Pill(text: "undone", color: .secondary) }
                    if newest && !run.undone { Pill(text: "newest", color: .blue) }
                }
                Text(dateText).font(.callout).foregroundStyle(.secondary)
                Text(detailText).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button("Show in Finder") { model.revealHolding(run.runDir) }
                .controlSize(.small)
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
    }

    private var dateText: String {
        guard let d = run.date else { return (run.runDir as NSString).lastPathComponent }
        return d.formatted(date: .complete, time: .shortened)
    }

    private var detailText: String {
        var parts: [String] = []
        if run.items > 0 { parts.append("\(run.items.formatted()) item\(run.items == 1 ? "" : "s")") }
        if run.bytes > 0 { parts.append(Format.bytes(run.bytes)) }
        parts.append((run.runDir as NSString).lastPathComponent)
        return parts.joined(separator: " · ")
    }
}
