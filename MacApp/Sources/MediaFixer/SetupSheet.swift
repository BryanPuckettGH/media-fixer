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
                VStack(alignment: .leading, spacing: 3) {
                    Text("Let's get Media Fixer ready").font(.title2.weight(.bold))
                    Text("Two things help Media Fixer do its job. Here is what this Mac has.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }

            step(ok: model.paths != nil, checking: model.checkingSetup,
                 title: model.paths.map { "Python \($0.pythonVersion) is ready" } ?? (model.setupProblem?.errorDescription ?? "Python 3")) {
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
                 title: model.ffprobePath != nil ? "ffprobe is ready (checks picture quality)"
                        : (useProbe ? "ffprobe (optional) is not installed" : "Scanning without ffprobe")) {
                if model.ffprobePath == nil {
                    Text("ffprobe (part of the free ffmpeg) checks the real picture quality of every file, because names often lie. Without it, quality is guessed from the names.")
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

            step(ok: model.chosenFolder != nil || model.report != nil, checking: false, optional: true, title: "Pick your library") {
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

    @ViewBuilder
    private func step<Content: View>(ok: Bool, checking: Bool, optional: Bool = false, title: String,
                                     @ViewBuilder content: () -> Content) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Group {
                if checking { ProgressView().controlSize(.small) }
                else {
                    Image(systemName: ok ? "checkmark.circle.fill" : (optional ? "exclamationmark.circle.fill" : "xmark.circle.fill"))
                        .font(.title2)
                        .foregroundStyle(ok ? .green : (optional ? .orange : .red))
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
