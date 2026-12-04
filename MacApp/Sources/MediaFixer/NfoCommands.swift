import PlexFixerKit
import SwiftUI

/// File ▸ Write Info Files (.nfo)… (after Import/Export). Only for a movie report made for
/// Kodi, Jellyfin or Emby.
/// Hook it up with `.commands { AppCommands(model: model); NfoCommands(model: model) }`.
struct NfoCommands: Commands {
    let model: AppModel
    private var store: NfoStore { NfoStore.shared }

    var body: some Commands {
        CommandGroup(after: .importExport) {
            Divider()
            Button("Write Info Files (.nfo)…") { store.requestWrite(model) }
                // Never while "Add New Downloads" is open (it may scan or add at the same time).
                .disabled(model.intake != nil || !store.canWrite(model))
        }
    }
}
