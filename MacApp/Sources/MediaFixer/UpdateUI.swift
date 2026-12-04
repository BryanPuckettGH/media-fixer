import AppKit
import PlexFixerKit
import SwiftUI

/// The "Update available" window and the "Check for Updates…" menu item. The window hosts itself
/// (AppKit), so it works from the menu, the About window and the launch check alike. It downloads
/// the disk image for this Mac to ~/Downloads, verifies it and opens it; it never swaps the app in place.
@MainActor
enum UpdateUI {
    private static var window: NSWindow?

    /// Called once (UpdateCommands does it): lets the launch check show the window.
    static func install() {
        guard UpdateChecker.shared.presenter == nil else { return }
        UpdateChecker.shared.presenter = { release in UpdateUI.show(release) }
    }

    static func show(_ release: ReleaseInfo) {
        let view = UpdateAvailableView(release: release, current: UpdateChecker.shared.currentVersion) { window?.close() }
        if let window {
            window.contentViewController = NSHostingController(rootView: view)
            window.makeKeyAndOrderFront(nil)
        } else {
            let w = NSWindow(contentViewController: NSHostingController(rootView: view))
            w.title = String(localized: "Software Update")
            w.styleMask = [.titled, .closable]
            w.isReleasedWhenClosed = false
            w.center()
            window = w
            w.makeKeyAndOrderFront(nil)
        }
        NSApp.activate(ignoringOtherApps: true)
    }

    /// "Check for Updates…": always asks GitHub now and always answers.
    static func checkNow() {
        install()
        Task { @MainActor in
            switch await UpdateChecker.shared.check() {
            case .available(let release):
                show(release)
            case .upToDate(let current):
                alert(String(localized: "Media Fixer is up to date"), String(localized: "You have the newest version, \(current)."))
            case .failed(let message):
                alert(String(localized: "Could not check for updates"), message + "\n\n" + String(localized: "You can always find the newest version at github.com/BryanPuckettGH/media-fixer/releases."))
            case .idle, .checking:
                break
            }
        }
    }

    private static func alert(_ title: String, _ text: String) {
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        a.addButton(withTitle: String(localized: "OK"))
        a.runModal()
    }
}

/// The window's content: what is new, and a Download button.
struct UpdateAvailableView: View {
    let release: ReleaseInfo
    let current: String
    let close: () -> Void

    @State private var downloading = false
    @State private var errorText: String?
    @State private var saved: URL?

    private var notes: AttributedString {
        let text = (release.body ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return AttributedString(String(localized: "No release notes.")) }
        let opts = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        return (try? AttributedString(markdown: text, options: opts)) ?? AttributedString(text)
    }

    private var asset: ReleaseInfo.Asset? { UpdateChecker.selectAsset(in: release) }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 14) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 64, height: 64)
                VStack(alignment: .leading, spacing: 4) {
                    Text("Media Fixer \(release.version) is available").font(.title2.weight(.semibold))
                    Text("You have \(current). Your library and settings are not touched by updating.")
                        .foregroundStyle(.secondary)
                }
            }
            Text("What's new").font(.headline)
            ScrollView {
                Text(notes)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10)
            }
            .frame(height: 220)
            .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.25)))

            if let saved {
                Label("Saved \(saved.lastPathComponent) to Downloads and opened it. Quit Media Fixer, then drag the new Media Fixer onto Applications and choose Replace.",
                      systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.green)
                    .fixedSize(horizontal: false, vertical: true)
            } else if let errorText {
                Label(errorText, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack {
                Button("Skip This Version") { UpdateChecker.shared.skip(release); close() }
                if let page = release.htmlURL.flatMap(URL.init(string:)) {
                    Button("Release Page") { NSWorkspace.shared.open(page) }
                }
                Spacer()
                if downloading { ProgressView().controlSize(.small) }
                Button("Later") { close() }.keyboardShortcut(.cancelAction)
                if saved == nil {
                    Button("Download") { download() }
                        .keyboardShortcut(.defaultAction)
                        .disabled(downloading || asset == nil)
                } else {
                    Button("Show in Finder") { if let saved { NSWorkspace.shared.activateFileViewerSelecting([saved]) } }
                        .keyboardShortcut(.defaultAction)
                }
            }
        }
        .padding(22)
        .frame(width: 520)
    }

    private func download() {
        guard let asset else { errorText = UpdateError.noMatchingAsset.localizedDescription; return }
        downloading = true
        errorText = nil
        Task { @MainActor in
            defer { downloading = false }
            do {
                let file = try await UpdateChecker.shared.download(asset)
                saved = file
                NSWorkspace.shared.activateFileViewerSelecting([file])
                NSWorkspace.shared.open(file)
            } catch {
                errorText = error.localizedDescription
            }
        }
    }
}

/// Media Fixer › Check for Updates…, right under About.
struct UpdateCommands: Commands {
    let model: AppModel

    init(model: AppModel) {
        self.model = model
        MainActor.assumeIsolated { UpdateUI.install() }
    }

    var body: some Commands {
        CommandGroup(after: .appInfo) {
            Button("Check for Updates…") { UpdateUI.checkNow() }
        }
    }
}

/// The About window's version line and button.
struct UpdateStatusRow: View {
    @State private var checker = UpdateChecker.shared

    var body: some View {
        VStack(spacing: 6) {
            Button("Check for Updates") { UpdateUI.checkNow() }
                .disabled(checker.state == .checking)
            switch checker.state {
            case .checking:
                Text("Checking…").font(.caption).foregroundStyle(.secondary)
            case .upToDate:
                Text("You have the newest version.").font(.caption).foregroundStyle(.secondary)
            case .available(let r):
                Button("Version \(r.version) is available") { UpdateUI.show(r) }
                    .buttonStyle(.link).font(.caption)
            case .failed:
                Text("Could not reach GitHub.").font(.caption).foregroundStyle(.secondary)
            case .idle:
                EmptyView()
            }
        }
    }
}
