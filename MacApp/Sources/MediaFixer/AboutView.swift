import AppKit
import PlexFixerKit
import SwiftUI

/// Custom About window: branding, the version with a Check for Updates button, credits and the trademark notice.
struct AboutView: View {
    private var version: String {
        let info = Bundle.main.infoDictionary
        let short = info?["CFBundleShortVersionString"] as? String ?? "2.0"
        if let build = info?["CFBundleVersion"] as? String, build != short { return String(localized: "Version \(short) (\(build))") }
        return String(localized: "Version \(short)")
    }

    private var usesTMDB: Bool {
        let cfg = LocalConfig.read(home: EngineLocator.homeDirectory())
        return (cfg["tmdb_api_key"] as? String).map { !$0.isEmpty } ?? false
    }

    var body: some View {
        VStack(spacing: 14) {
            Image(nsImage: NSApp.applicationIconImage)
                .resizable()
                .frame(width: 96, height: 96)
                .shadow(radius: 4, y: 2)
            VStack(spacing: 4) {
                Text("Media Fixer").font(.title.weight(.bold))
                Text(version).font(.callout).foregroundStyle(.secondary)
            }
            UpdateStatusRow()
            VStack(spacing: 2) {
                Text("Made by Bryan at South Florida Media").font(.callout)
                Text("© 2026 South Florida Media").font(.caption).foregroundStyle(.secondary)
            }
            Divider()
            VStack(alignment: .leading, spacing: 8) {
                Text("Credits").font(.headline)
                if usesTMDB {
                    Text("This product uses the TMDB API but is not endorsed or certified by TMDB.")
                }
                HStack(spacing: 4) {
                    Text("TV show information from")
                    Link("TVmaze", destination: URL(string: "https://www.tvmaze.com")!)
                }
                Text("Free movie information from IMDb suggestions, Cinemeta and Wikidata.")
                Text("Picture quality checked with ffprobe from the FFmpeg project.")
                Text("Plex, Jellyfin, Emby, Kodi and Infuse are trademarks of their owners. Media Fixer is not affiliated with them.")
                    .foregroundStyle(.secondary)
            }
            .font(.caption)
            .frame(maxWidth: .infinity, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
        }
        .padding(26)
        .frame(width: 400)
    }
}
