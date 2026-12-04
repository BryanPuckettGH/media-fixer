import AppKit
import PlexFixerKit
import SwiftUI

struct WelcomeView: View {
    @Environment(AppModel.self) private var model
    @State private var dropTargeted = false

    var body: some View {
        @Bindable var model = model
        HStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    header
                    dropZone
                    if let folder = model.chosenFolder { chosenCard(folder) }
                    if let problem = model.setupProblem { setupProblemCard(problem) }
                    HStack(spacing: 12) {
                        Button { model.openPreviousReport() } label: {
                            Label("Open a Previous Report…", systemImage: "doc.text.magnifyingglass")
                        }
                        .controlSize(.large)
                        Button { model.openIntake() } label: {
                            Label("Add New Downloads…", systemImage: "tray.and.arrow.down")
                        }
                        .controlSize(.large)
                        .disabled(model.isBusy || model.paths == nil)
                        .help("Give finished movie downloads tidy names and move them into your movie library")
                        if model.report != nil {
                            Button { model.screen = .results } label: {
                                Label("Back to \(model.report?.libraryName ?? "the report")", systemImage: "arrow.uturn.backward")
                            }
                            .controlSize(.large)
                        }
                    }
                }
                .padding(36)
                .frame(maxWidth: 760, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .safeAreaInset(edge: .bottom) {
                Text("by South Florida Media")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
                    .frame(maxWidth: .infinity)
                    .padding(.bottom, 10)
            }
            Divider()
            sidebar
                .frame(width: 300)
                .background(.background.secondary)
        }
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 16) {
            Image(systemName: "wand.and.stars.inverse")
                .accessibilityHidden(true)
                .font(.system(size: 34, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 64, height: 64)
                .background(LinearGradient(colors: [.orange, .pink], startPoint: .topLeading, endPoint: .bottomTrailing),
                            in: RoundedRectangle(cornerRadius: 16))
                .shadow(color: .orange.opacity(0.3), radius: 8, y: 3)
            VStack(alignment: .leading, spacing: 4) {
                Text("Media Fixer").font(.largeTitle.weight(.bold))
                Text("Find duplicates, junk and messy names in your movie and TV library, and tidy it up safely.")
                    .font(.title3)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var dropZone: some View {
        // Once a folder is picked, the Scan button is the main action, so this one steps back.
        let picked = model.chosenFolder != nil
        return Button { model.chooseFolder() } label: {
            VStack(spacing: 14) {
                Image(systemName: dropTargeted ? "folder.fill.badge.plus" : "folder.badge.plus")
                    .font(.system(size: 54, weight: .light))
                    .foregroundStyle(dropTargeted ? Color.accentColor : .secondary)
                    .symbolEffect(.bounce, value: dropTargeted)
                    .accessibilityHidden(true)
                Text("Drop your Movies or TV Shows folder here")
                    .font(.title2.weight(.semibold))
                Text("or")
                    .foregroundStyle(.secondary)
                Text(picked ? "Choose Another Folder…" : "Choose Folder…")
                    .font(.headline)
                    .padding(.horizontal, 18)
                    .padding(.vertical, 8)
                    .background(picked ? AnyShapeStyle(.fill.secondary) : AnyShapeStyle(Color.accentColor), in: Capsule())
                    .foregroundStyle(picked ? Color.primary : Color.white)
                Text("Pick the folder that holds all your movie folders, for example Media › Movies.\nScanning only reads. Nothing is changed until you say so.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity, minHeight: 280)
            .background(dropTargeted ? AnyShapeStyle(Color.accentColor.opacity(0.08)) : AnyShapeStyle(.fill.quaternary),
                        in: RoundedRectangle(cornerRadius: 22))
            .overlay(
                RoundedRectangle(cornerRadius: 22)
                    .strokeBorder(style: StrokeStyle(lineWidth: 2, dash: [8, 6]))
                    .foregroundStyle(dropTargeted ? Color.accentColor : Color.secondary.opacity(0.4))
            )
            .contentShape(RoundedRectangle(cornerRadius: 22))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(picked ? "Choose another folder" : "Choose your Movies or TV Shows folder")
        .accessibilityHint("You can also drop a folder here")
        .onDrop(of: [.fileURL], isTargeted: $dropTargeted) { providers in
            guard let provider = providers.first else { return false }
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                guard let url else { return }
                Task { @MainActor in model.setChosenFolder(url) }
            }
            return true
        }
    }

    private func chosenCard(_ folder: URL) -> some View {
        @Bindable var model = model
        return VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                Image(systemName: model.chosenType.symbol)
                    .accessibilityHidden(true)
                    .font(.title)
                    .foregroundStyle(Color.accentColor)
                    .frame(width: 44, height: 44)
                    .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
                VStack(alignment: .leading, spacing: 2) {
                    Text(folder.lastPathComponent).font(.title3.weight(.semibold))
                    Text(Self.shortPath(folder.path))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .textSelection(.enabled)
                        .help(folder.path)
                }
                Spacer()
                Button { model.chosenFolder = nil } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain)
                    .foregroundStyle(.secondary)
                    .help("Choose another folder")
                    .accessibilityLabel("Clear the chosen folder")
            }
            HStack(spacing: 12) {
                Text("This folder has:")
                Picker("Library type", selection: $model.chosenType) {
                    ForEach(LibraryType.allCases) { t in Label(t.title, systemImage: t.symbol).tag(t) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 240)
            }
            if let s = model.suggestedType, s != model.chosenType {
                Banner(symbol: "lightbulb.fill",
                       text: s == .tv ? String(localized: "The names look like TV episodes (S01E02). Is this a TV Shows folder?")
                                      : String(localized: "The names look like movies. Is this a Movies folder?"),
                       tint: .orange, buttonTitle: String(localized: "Switch to \(s.title)")) { model.chosenType = s }
            }
            HStack {
                Button {
                    model.startScan(folder: folder.path, type: model.chosenType)
                } label: {
                    Label("Scan \(model.chosenType == .movies ? "Movies" : "TV Shows")", systemImage: "magnifyingglass")
                        .frame(minWidth: 160)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .keyboardShortcut(.defaultAction)
                .disabled(model.paths == nil || model.isBusy)
                Text("Reading only. Your files are not changed.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
        }
        .cardBackground()
    }

    /// "/Users/me/Movies" → "~/Movies", so the path fits and reads easily.
    static func shortPath(_ path: String) -> String {
        (path as NSString).abbreviatingWithTildeInPath
    }

    private func setupProblemCard(_ problem: LocatorError) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(problem.errorDescription ?? String(localized: "Media Fixer is not ready"), systemImage: "exclamationmark.triangle.fill")
                .font(.headline)
                .foregroundStyle(.orange)
            Text(problem.helpText).font(.callout).fixedSize(horizontal: false, vertical: true)
            HStack {
                SettingsLink { Text("Open Settings…") }
                Button("Check Again") { Task { await model.checkSetup() } }
            }
        }
        .cardBackground()
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 18) {
            checklist
            Divider()
            Text("Recent libraries").font(.headline)
            if model.recents.isEmpty {
                Text("Libraries you scan show up here.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(model.recents) { r in RecentRow(recent: r) }
                    }
                }
                .accessibilityLabel("Recent libraries")
            }
            Spacer()
        }
        .padding(20)
    }

    private var checklist: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Ready to go?").font(.headline)
            // The helper programs only show up when one is missing; when all is well, there is
            // nothing technical to read.
            if somethingMissing {
                CheckRow(ok: model.paths != nil, checking: model.checkingSetup,
                         title: model.paths != nil ? String(localized: "Media Fixer's engine is ready") : String(localized: "Media Fixer's engine is missing"),
                         help: model.paths == nil ? String(localized: "Needs Apple's free Command Line Tools. Help Me Set Up shows how.") : nil)
                CheckRow(ok: model.ffprobePath != nil, checking: model.checkingSetup,
                         title: model.ffprobePath != nil ? String(localized: "Movie checker is ready") : String(localized: "Movie checker (checks picture quality)"),
                         help: model.ffprobePath == nil ? String(localized: "Optional. Without it, quality is guessed from the file names.") : nil,
                         optional: true)
            }
            CheckRow(ok: model.chosenFolder != nil || model.report != nil, checking: false,
                     title: String(localized: "Library folder picked"), help: nil)
            if somethingMissing {
                Button("Help Me Set Up…") { model.activeSheet = .setup }
                    .controlSize(.small)
                    .disabled(model.checkingSetup)
            }
        }
    }
}

private extension WelcomeView {
    var somethingMissing: Bool {
        !model.checkingSetup && (model.paths == nil || model.ffprobePath == nil)
    }
}

private struct CheckRow: View {
    let ok: Bool
    let checking: Bool
    let title: String
    let help: String?
    var optional = false

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Group {
                if checking { ProgressView().controlSize(.small) }
                else {
                    Image(systemName: ok ? "checkmark.circle.fill" : (optional ? "exclamationmark.circle.fill" : "circle"))
                        .foregroundStyle(ok ? .green : (optional ? .orange : .secondary))
                        .accessibilityLabel(ok ? "Done" : (optional ? "Optional, missing" : "Not yet"))
                }
            }
            .frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.callout)
                if let help, !checking {
                    Text(help).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }
}

private struct RecentRow: View {
    @Environment(AppModel.self) private var model
    let recent: RecentLibrary
    @State private var hovering = false

    var body: some View {
        // A real button, so Tab (with keyboard navigation on), Space and VoiceOver can open it.
        Button { model.setChosenFolder(URL(fileURLWithPath: recent.path), type: recent.type) } label: {
            HStack(spacing: 10) {
                Image(systemName: recent.type.symbol).foregroundStyle(Color.accentColor).frame(width: 20)
                    .accessibilityLabel(recent.type.title)
                VStack(alignment: .leading, spacing: 1) {
                    Text(recent.name).font(.callout.weight(.medium)).lineLimit(1)
                    Text(recent.lastScan.map { String(localized: "Scanned \($0.formatted(.relative(presentation: .named)))") }
                         ?? WelcomeView.shortPath(recent.path))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                Spacer()
            }
            .padding(8)
            .background(hovering ? Color.accentColor.opacity(0.10) : .clear, in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityHint("Picks this library")
        .help(recent.path)
        .contextMenu {
            Button("Scan Now") { model.startScan(folder: recent.path, type: recent.type) }
            if let r = recent.lastReport {
                Button("Open Last Report") { Task { await model.openReport(at: URL(fileURLWithPath: r)) } }
            }
            Divider()
            Button("Remove from List") { model.forget(recent) }
        }
    }
}
