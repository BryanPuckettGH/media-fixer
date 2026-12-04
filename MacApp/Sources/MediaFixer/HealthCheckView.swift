import AppKit
import PlexFixerKit
import SwiftUI

/// "Check for Damaged Videos": decodes the start, middle and end of every video with
/// ffmpeg (read-only) and lists the ones that are damaged. A self-contained card, made
/// to sit at the top of the Quality section.
struct HealthCheckView: View {
    @Environment(AppModel.self) private var model
    @Bindable var store: LibraryToolsStore
    @State private var filter: HealthStatus = .damaged

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            progress
            if let report = currentReport { results(report) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .cardBackground()
        .task(id: model.report?.reportDir) {
            if let dir = model.report?.reportDir { store.loadSavedHealth(reportDir: dir) }
        }
        .sheet(isPresented: $store.showFFmpegHelp) { FFmpegHelpSheet() }
    }

    private var currentReport: HealthReport? {
        guard let dir = model.report?.reportDir, store.healthReportDir == dir else { return nil }
        return store.health
    }

    private var header: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "stethoscope")
                .font(.title2)
                .foregroundStyle(.red)
                .frame(width: 34, height: 34)
                .background(Color.red.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
            VStack(alignment: .leading, spacing: 3) {
                Text("Check for Damaged Videos").font(.headline)
                Text("Plays a few seconds from the start, middle and end of every movie to find broken or incomplete downloads. Nothing is changed.")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            if store.healthPhase.isRunning {
                Button("Stop") { store.stopHealthCheck() }
                    .disabled(store.healthPhase == .stopping)
            } else {
                Button(currentReport == nil ? "Check for Damaged Videos" : "Check Again") {
                    if let dir = model.report?.reportDir { store.startHealthCheck(reportDir: dir) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(model.report == nil || model.readOnly || model.report?.libraryReachable != true)
                .help(model.report?.libraryReachable == true ? "Read-only: nothing in your library is changed" : "The library folder can't be found right now")
            }
        }
    }

    @ViewBuilder
    private var progress: some View {
        switch store.healthPhase {
        case .running(let done, let total, let message):
            VStack(alignment: .leading, spacing: 4) {
                if total > 0 {
                    ProgressView(value: Double(done), total: Double(total))
                    Text("Checked \(done.formatted()) of \(total.formatted())").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                } else {
                    ProgressView().controlSize(.small)
                }
                if let message { Text(message).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle) }
            }
        case .stopping:
            HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Stopping…").font(.callout).foregroundStyle(.secondary) }
        case .failed(let message):
            Label(message, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).font(.callout)
        case .idle:
            EmptyView()
        }
    }

    @ViewBuilder
    private func results(_ report: HealthReport) -> some View {
        let s = report.summary
        Divider()
        HStack {
            Picker("Show", selection: $filter) {
                Text("Damaged (\(s.damaged.formatted()))").tag(HealthStatus.damaged)
                Text("Plays OK (\(s.ok.formatted()))").tag(HealthStatus.ok)
                Text("Not checked (\(s.unchecked.formatted()))").tag(HealthStatus.unchecked)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .frame(maxWidth: 460)
            Spacer()
            if !report.complete {
                Pill(text: String(localized: "stopped part way"), color: .orange)
            }
        }
        let rows = report.videos(filter)
        if rows.isEmpty {
            Text(emptyText(filter)).font(.callout).foregroundStyle(.secondary).padding(.vertical, 4)
        } else {
            LazyVStack(alignment: .leading, spacing: 8) {
                ForEach(rows) { v in
                    HealthRow(video: v, store: store, root: report.root)
                    if v.id != rows.last?.id { Divider() }
                }
            }
        }
    }

    private func emptyText(_ s: HealthStatus) -> String {
        switch s {
        case .damaged: return String(localized: "No damaged videos were found.")
        case .ok: return String(localized: "No video has been confirmed to play yet.")
        case .unchecked: return String(localized: "Every video could be checked.")
        }
    }
}

private struct HealthRow: View {
    let video: VideoHealth
    let store: LibraryToolsStore
    let root: String

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol).foregroundStyle(tint).font(.body.weight(.semibold)).frame(width: 18)
            VStack(alignment: .leading, spacing: 3) {
                Text(store.searchName(relpath: video.relpath)).font(.callout.weight(.medium))
                PathText(path: video.relpath, font: .caption)
                if video.status != .ok {
                    ForEach(Array(video.problems.enumerated()), id: \.offset) { _, p in
                        Text(p).font(.callout).fixedSize(horizontal: false, vertical: true)
                    }
                    if video.problems.isEmpty { Text(video.plainProblem).font(.callout) }
                }
            }
            Spacer(minLength: 8)
            if let size = video.sizeBytes { Text(Format.bytes(size)).font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
            Button("Reveal") { store.reveal(video.relpath, root: root) }.controlSize(.small)
            if video.status == .damaged {
                Button("Re-download this one") { store.copyForRedownload(relpath: video.relpath) }
                    .controlSize(.small)
                    .help("Copies the movie's name so you can find a fresh copy. Nothing is downloaded or removed.")
            }
        }
        .contextMenu {
            Button("Reveal in Finder") { store.reveal(video.relpath, root: root) }
            if video.status == .damaged { Button("Re-download this one") { store.copyForRedownload(relpath: video.relpath) } }
        }
    }

    private var symbol: String {
        switch video.status {
        case .damaged: return "xmark.octagon.fill"
        case .ok: return "checkmark.circle.fill"
        case .unchecked: return "questionmark.circle"
        }
    }

    private var tint: Color {
        switch video.status {
        case .damaged: return .red
        case .ok: return .green
        case .unchecked: return .gray
        }
    }
}

/// Why the check needs ffmpeg, and how to get it. Read-only: Media Fixer installs nothing.
struct FFmpegHelpSheet: View {
    @Environment(\.dismiss) private var dismiss
    private let brew = FFmpegLocator.homebrewInstalled()

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                Image(systemName: "film.stack").font(.largeTitle).foregroundStyle(.orange)
                Text("The damage check needs ffmpeg").font(.title2.weight(.semibold))
            }
            Text("Media Fixer comes with ffprobe, which reads a video's details. To find damaged videos it has to play pieces of each one, and that needs ffmpeg, a free tool that is not included.")
                .fixedSize(horizontal: false, vertical: true)
            if brew {
                Text("Homebrew is installed on this Mac. Open Terminal, run this, then press Check for Damaged Videos again:")
                    .fixedSize(horizontal: false, vertical: true)
                HStack {
                    Text(FFmpegLocator.installCommand)
                        .font(.body.monospaced())
                        .textSelection(.enabled)
                        .padding(8)
                        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 6))
                    Button("Copy") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(FFmpegLocator.installCommand, forType: .string)
                    }
                }
            } else {
                Text("The easiest way is Homebrew (brew.sh): install it, then run “\(FFmpegLocator.installCommand)” in Terminal. Media Fixer looks for ffmpeg in /opt/homebrew/bin and /usr/local/bin.")
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text("Everything else in Media Fixer works without it.").font(.callout).foregroundStyle(.secondary)
            HStack {
                Spacer()
                Button("OK") { dismiss() }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(24)
        .frame(width: 480)
    }
}
