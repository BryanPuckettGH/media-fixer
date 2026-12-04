import PlexFixerKit
import SwiftUI

/// Settings: "Connect to my media server" (off by default). Lets Media Fixer tell
/// Plex, Jellyfin, Emby or Kodi to rescan after a fix, so nobody has to
/// remember to do it by hand.
struct MediaServerSettings: View {
    @Environment(AppModel.self) private var model
    @Bindable var store: MediaServerStore = .shared
    @State private var secret = ""
    @State private var secretSaved = false

    var body: some View {
        Section {
            Toggle("Connect to my media server", isOn: $store.enabled)
            Footnote(text: String(localized: "After each fix, Media Fixer asks your media server to rescan, so your changes show up right away. Off: rescan the library in your media server yourself."))
            if store.enabled {
                Picker("Media server", selection: $store.kind) {
                    ForEach(MediaServerKind.allCases) { Text($0.title).tag($0) }
                }
                TextField("Address", text: $store.url, prompt: Text(store.kind.exampleURL))
                    .textContentType(.URL)
                    .autocorrectionDisabled()
                Footnote(text: String(localized: "Leave it empty when \(store.serverName) runs on this Mac."))
                if store.kind.hasUser {
                    TextField("User name", text: $store.kodiUser, prompt: Text("Only if Kodi asks for one"))
                        .autocorrectionDisabled()
                }
                HStack {
                    SecureField(store.kind.secretLabel, text: $secret,
                                prompt: Text(store.hasSecret ? String(localized: "Saved in your Keychain") : secretPrompt))
                    Button("Save") {
                        secretSaved = store.saveSecret(secret)
                        secret = ""
                    }
                    .disabled(secret.isEmpty)
                    if store.hasSecret {
                        Button("Remove") { store.removeSecret(); secretSaved = false }
                    }
                    if secretSaved && store.hasSecret {
                        Label("Saved", systemImage: "checkmark").foregroundStyle(.green).font(.callout)
                    }
                }
                Footnote(text: secretHelp)
                HStack {
                    Button("Test Connection") {
                        store.attach(paths: model.paths, home: model.home)
                        Task { await store.testConnection() }
                    }
                    .disabled(store.connection.isWorking)
                    StatusLine(status: store.connection)
                }
                Toggle("Rescan automatically after each fix", isOn: $store.autoRefresh)
                    .disabled(!store.isConfigured)
                RefreshStatus(store: store)
            }
        } header: {
            Text("Media server")
        }
        .onAppear { store.attach(paths: model.paths, home: model.home) }
        .onChange(of: store.kind) { _, _ in secret = ""; secretSaved = false }
    }

    private var secretPrompt: String {
        store.kind == .kodi ? String(localized: "Only if Kodi asks for one") : String(localized: "Paste it here")
    }

    private var secretHelp: String {
        switch store.kind {
        case .plex:
            return String(localized: "To find your token: open Plex in a web browser, open any movie, click ⋯ › Get Info › View XML. The address that opens ends with X-Plex-Token=…; paste the part after the = sign. It is kept in your Keychain, never in a file or log.")
        case .jellyfin:
            return String(localized: "In Jellyfin: Dashboard › API Keys › +. Name it Media Fixer and paste the key here. It is kept in your Keychain, never in a file or log.")
        case .emby:
            return String(localized: "In Emby: Settings › Advanced › API Keys › New API Key. Name it Media Fixer and paste the key here. It is kept in your Keychain, never in a file or log.")
        case .kodi:
            return String(localized: "In Kodi, turn on Settings › Services › Control › Allow remote control via HTTP. The password, if you set one there, is kept in your Keychain.")
        }
    }
}

/// The last rescan, and "Empty Trash in Plex" once a rescan succeeded.
/// Also usable after a fix (for example in the outcome sheet).
struct RefreshStatus: View {
    @Bindable var store: MediaServerStore
    @State private var confirmTrash = false

    var body: some View {
        if store.refresh != .idle {
            StatusLine(status: store.refresh)
        }
        if store.canEmptyTrash {
            HStack {
                Button("Empty Trash in Plex…") { confirmTrash = true }
                StatusLine(status: store.trash)
            }
            .confirmationDialog("Empty the trash in Plex?", isPresented: $confirmTrash) {
                Button("Empty Trash", role: .destructive) { Task { await store.emptyTrash() } }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text(MediaServerStore.emptyTrashWarning)
            }
        } else if store.trash != .idle {
            StatusLine(status: store.trash)
        }
    }
}

private struct StatusLine: View {
    let status: MediaServerStore.Status

    var body: some View {
        switch status {
        case .idle:
            EmptyView()
        case .working(let text):
            HStack(spacing: 6) {
                ProgressView().controlSize(.small)
                Text(text).font(.caption).foregroundStyle(.secondary)
            }
        case .succeeded(let text):
            Label(text, systemImage: "checkmark.circle.fill")
                .font(.caption).foregroundStyle(.green)
                .fixedSize(horizontal: false, vertical: true)
        case .failed(let text):
            Label(text, systemImage: "exclamationmark.triangle.fill")
                .font(.caption).foregroundStyle(.orange)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
        }
    }
}
