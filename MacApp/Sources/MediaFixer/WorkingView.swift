import PlexFixerKit
import SwiftUI

/// Live progress while the engine scans or fixes.
struct WorkingView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if let job = model.job {
            JobProgress(job: job)
        } else {
            ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

private struct JobProgress: View {
    @Environment(AppModel.self) private var model
    let job: Job

    var body: some View {
        VStack(spacing: 26) {
            Spacer(minLength: 20)
            ZStack {
                Circle().fill(Color.accentColor.opacity(0.12)).frame(width: 120, height: 120)
                Image(systemName: PhaseNames.symbol(for: job.phase))
                    .font(.system(size: 48, weight: .regular))
                    .foregroundStyle(Color.accentColor)
                    .symbolEffect(.pulse, options: .repeating, isActive: !job.cancelRequested)
                    .contentTransition(.symbolEffect(.replace))
            }
            VStack(spacing: 6) {
                Text(job.title).font(.largeTitle.weight(.bold))
                Text(PhaseNames.title(for: job.phase))
                    .font(.title3.weight(.medium))
                    .foregroundStyle(.secondary)
                    .contentTransition(.opacity)
                if let m = job.phaseMessage, !m.isEmpty, m != PhaseNames.title(for: job.phase) {
                    Text(m).font(.callout).foregroundStyle(.tertiary).lineLimit(2).multilineTextAlignment(.center)
                }
            }
            VStack(spacing: 8) {
                if job.total > 0 {
                    ProgressView(value: Double(min(job.done, job.total)), total: Double(job.total))
                        .progressViewStyle(.linear)
                    HStack {
                        Text("\(job.done.formatted()) of \(job.total.formatted())")
                        Spacer()
                        Text("\(Int((Double(job.done) / Double(max(job.total, 1)) * 100).rounded()))%")
                    }
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(.secondary)
                } else {
                    ProgressView().progressViewStyle(.linear)
                }
                TimelineView(.periodic(from: .now, by: 1)) { context in
                    Text("Time so far: \(Format.clock(context.date.timeIntervalSince(job.startedAt)))")
                        .font(.callout.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: 520)

            if !job.steps.isEmpty { steps.frame(maxWidth: 520) }

            if let last = job.messages.last {
                Text(last)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                    .frame(maxWidth: 560)
                    .multilineTextAlignment(.center)
            }

            HStack(spacing: 12) {
                TimelineView(.periodic(from: .now, by: 1)) { context in
                    stopButton(overdue: isOverdue(at: context.date))
                }
                if let log = job.logURL {
                    Button("Show Details") { model.openLog(log) }.controlSize(.large)
                }
            }
            Text(job.changesFiles
                 ? "Stopping is safe: Media Fixer stops between two files, and everything done so far can be undone."
                 : "Scanning only reads your library. You can stop at any time.")
                .font(.callout)
                .foregroundStyle(.secondary)
            Spacer(minLength: 20)
        }
        .padding(40)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .alert("Stop right now?", isPresented: $confirmForceStop) {
            Button("Stop Now", role: .destructive) { model.forceStopJob() }
            Button("Keep Waiting", role: .cancel) {}
        } message: {
            Text(job.changesFiles
                 ? "Media Fixer has not stopped yet. Stopping it right now may leave the file it is moving half-way, and that last file may be missing from the undo list. Everything finished before it can still be undone."
                 : "The scan has not stopped yet. Stopping it right now is safe: scanning changes nothing.")
        }
    }

    @State private var confirmForceStop = false

    /// Stop was pressed some time ago and the engine is still running.
    private func isOverdue(at now: Date) -> Bool {
        guard job.cancelRequested, let at = job.cancelRequestedAt else { return false }
        return now.timeIntervalSince(at) >= AppModel.forceStopDelay
    }

    @ViewBuilder
    private func stopButton(overdue: Bool) -> some View {
        let title = !job.cancelRequested ? String(localized: "Stop") : (overdue ? String(localized: "Stop Now…") : String(localized: "Stopping…"))
        Button(role: .cancel) {
            if overdue { confirmForceStop = true } else { model.cancelJob() }
        } label: {
            Label(title, systemImage: "stop.fill").frame(minWidth: 100)
        }
        .controlSize(.large)
        // Escape must never stop a run that is moving files: only a deliberate click does.
        .keyboardShortcut(job.changesFiles ? nil : KeyboardShortcut.cancelAction)
        .disabled(job.cancelRequested && !overdue)
    }

    private var steps: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(job.steps) { step in
                HStack(spacing: 10) {
                    Group {
                        switch step.state {
                        case .waiting: Image(systemName: "circle").foregroundStyle(.tertiary)
                        case .running: ProgressView().controlSize(.small)
                        case .done: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                        case .failed: Image(systemName: "xmark.circle.fill").foregroundStyle(.red)
                        }
                    }
                    .frame(width: 18)
                    Text("\(step.id + 1). \(step.title)")
                        .font(.callout.weight(step.state == .running ? .semibold : .regular))
                        .foregroundStyle(step.state == .waiting ? .secondary : .primary)
                }
            }
        }
        .cardBackground()
    }
}

/// "Your library is tidy" after Fix Everything.
struct SuccessView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        ScrollView {
            VStack(spacing: 22) {
                Image(systemName: "checkmark.seal.fill")
                    .font(.system(size: 84))
                    .foregroundStyle(.green.gradient)
                    .symbolEffect(.bounce, value: model.screen)
                    .padding(.top, 40)
                Text("Your library is tidy").font(.system(size: 36, weight: .bold, design: .rounded))
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(model.finalSummary, id: \.self) { line in
                        Label(line, systemImage: "checkmark").font(.title3)
                    }
                    Label("Nothing was deleted. Removed files are in the holding folder, and every change can be undone.",
                          systemImage: "lock.shield")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: 620, alignment: .leading)
                .cardBackground()

                if let m = model.report?.movies { stillToLookAt(m) }

                HStack(spacing: 12) {
                    Button { model.screen = .results; model.section = .overview } label: {
                        Label("See the Library", systemImage: "square.grid.2x2").frame(minWidth: 150)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                    Button { model.revealHolding(nil) } label: {
                        Label("Show Holding Folder", systemImage: "folder")
                    }
                    .controlSize(.large)
                    Button { model.screen = .results; model.section = .history } label: {
                        Label("History & Undo", systemImage: "clock.arrow.circlepath")
                    }
                    .controlSize(.large)
                }
                Text("Next: let \(MediaTarget.current().serverName) scan the library, check a few movies, and when you are happy delete the dated folder inside the holding folder to free the space.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 560)
                    .padding(.bottom, 30)
            }
            .frame(maxWidth: .infinity)
            .padding(.horizontal, 30)
        }
    }

    @ViewBuilder
    private func stillToLookAt(_ m: LibraryIndex) -> some View {
        let items: [(String, Int, ResultSection)] = [
            (String(localized: "Duplicates that need a look"), m.duplicates.filter(\.needsLook).count, .duplicates),
            (String(localized: "Movies that kept their names"), m.layout.filter(\.changed).count, .rename),
            (String(localized: "Duplicates and junk still to clean up"), m.automaticCleanupCount, .cleanup),
            (String(localized: "Very low quality or unreadable files"), m.quality.count, .quality),
            (String(localized: "Movies missing artwork"), m.missingArt.count, .attention),
            (String(localized: "Left alone (something's in the way)"), m.leftAlone.count, .attention),
        ].filter { $0.1 > 0 }
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Text("Still worth a look").font(.headline)
                ForEach(items, id: \.0) { item in
                    Button {
                        model.screen = .results
                        model.section = item.2
                    } label: {
                        HStack {
                            Text(item.0)
                            Spacer()
                            Text(item.1.formatted()).monospacedDigit().foregroundStyle(.secondary)
                            Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .frame(maxWidth: 620, alignment: .leading)
            .cardBackground()
        }
    }
}
