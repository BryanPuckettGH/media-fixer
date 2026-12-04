import AppKit
import PlexFixerKit
import SwiftUI

/// First-run checklist, shown when something Media Fixer needs is missing.
/// The app ships its own Python and ffprobe (Contents/Resources/runtime), so this normally shows both
/// ready. Slim builds, or a Mac where the bundled copy cannot run, fall back to Homebrew or Apple's
/// Command Line Tools for Python 3; ffprobe is optional.
struct SetupSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @AppStorage(SettingsKey.useProbe) private var useProbe = true
    @AppStorage("setup.ffprobeAsked") private var ffprobeAsked = false
    @State private var copied = false
    @State private var installStarted = false

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 14) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 56, height: 56)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Let's get Media Fixer ready").font(.title2.weight(.bold))
                    Text("Here is what this Mac already has, and what is left to do.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }

            if !somethingMissing {
                step(ok: true, checking: model.checkingSetup, title: String(localized: "Everything Media Fixer needs is ready")) {
                    Text("This copy of Media Fixer brings its own engine and movie checker.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            } else {
            step(ok: model.paths != nil, checking: model.checkingSetup,
                 title: model.paths != nil ? String(localized: "Media Fixer's engine is ready")
                        : (model.setupProblem?.errorDescription ?? String(localized: "Media Fixer's engine is missing"))) {
                if model.paths == nil {
                    if model.setupProblem == .engineNotFound {
                        Text(LocatorError.engineNotFound.helpText).font(.callout).foregroundStyle(.secondary)
                    } else {
                        Text(model.setupProblem?.helpText ?? "").font(.callout).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        HStack {
                            Button(installStarted ? "Installer Opened" : "Install…") {
                                EngineLocator.installCommandLineTools()
                                installStarted = true
                            }
                            .buttonStyle(.borderedProminent)
                            Button("Check Again") { Task { await model.checkSetup() } }
                            SettingsLink { Text("Choose Python…") }
                        }
                        if installStarted {
                            Text("Apple's installer opens in its own window. When it says the software was installed, press Check Again.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }

            step(ok: model.ffprobePath != nil || !useProbe, checking: model.checkingSetup, optional: true,
                 title: model.ffprobePath != nil ? String(localized: "Movie checker is ready (checks picture quality)")
                        : (useProbe ? String(localized: "Movie checker (optional) is not installed") : String(localized: "Scanning without the movie checker"))) {
                if model.ffprobePath == nil {
                    Text("The movie checker (ffprobe, part of the free ffmpeg) looks at the real picture quality of every file, because names often lie. Without it, quality is guessed from the names.")
                        .font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    if useProbe {
                        HStack {
                            Button(copied ? "Copied" : "Copy Install Command") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString("brew install ffmpeg", forType: .string)
                                copied = true
                            }
                            Link("Get Homebrew at brew.sh", destination: URL(string: "https://brew.sh")!)
                            Spacer()
                            Button("Continue Without It") {
                                useProbe = false
                                ffprobeAsked = true
                            }
                        }
                        Text("In Terminal: brew install ffmpeg   (needs Homebrew from brew.sh)")
                            .font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                    } else {
                        Text("You can turn checking back on in Settings › Checking Files after installing ffmpeg.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }

            }

            step(ok: model.chosenFolder != nil || model.report != nil, checking: false, todo: true, title: String(localized: "Pick your library")) {
                Text("Then drop your Movies or TV Shows folder on the window, or press Choose Folder.")
                    .font(.callout).foregroundStyle(.secondary)
            }

            HStack {
                Button("Check Again") { Task { await model.checkSetup() } }
                Spacer()
                Button("Done") {
                    ffprobeAsked = true
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(26)
        .frame(width: 620)
    }

    /// The engine and movie-checker rows are technical, so they only show when one of them needs attention.
    private var somethingMissing: Bool {
        model.checkingSetup || model.paths == nil || (model.ffprobePath == nil && useProbe)
    }

    /// One row. `optional` marks a missing extra (orange "!"); `todo` marks a step that is simply
    /// not done yet (an empty circle, no warning).
    @ViewBuilder
    private func step<Content: View>(ok: Bool, checking: Bool, optional: Bool = false, todo: Bool = false, title: String,
                                     @ViewBuilder content: () -> Content) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Group {
                if checking { ProgressView().controlSize(.small) }
                else if ok {
                    Image(systemName: "checkmark.circle.fill").font(.title2).foregroundStyle(.green)
                        .accessibilityLabel("Done")
                } else if todo {
                    Image(systemName: "circle").font(.title2).foregroundStyle(.secondary)
                        .accessibilityLabel("To do")
                } else {
                    Image(systemName: optional ? "exclamationmark.circle.fill" : "xmark.circle.fill")
                        .font(.title2)
                        .foregroundStyle(optional ? .orange : .red)
                        .accessibilityLabel(optional ? "Optional, missing" : "Missing")
                }
            }
            .frame(width: 26)
            VStack(alignment: .leading, spacing: 8) {
                Text(title).font(.headline)
                content()
            }
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(Color.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 12))
    }
}
