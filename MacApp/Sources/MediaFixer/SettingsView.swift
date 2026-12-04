import AppKit
import PlexFixerKit
import SwiftUI

/// Settings window (⌘,). Every choice is saved with @AppStorage and turned into
/// engine flags by ScanOptions / EngineArgs (PlexFixerKit). Changes apply to the next scan.
/// Five tabs: online lookups live in Naming, the Python choice in Advanced.
struct SettingsView: View {
    var body: some View {
        TabView {
            GeneralSettings().tabItem { Label("General", systemImage: "gearshape") }
            DuplicateSettings().tabItem { Label("Duplicates", systemImage: "square.on.square") }
            NamingSettings().tabItem { Label("Naming", systemImage: "character.cursor.ibeam") }
            CheckingSettings().tabItem { Label("Checking Files", systemImage: "film.stack") }
            AdvancedSettings().tabItem { Label("Advanced", systemImage: "gearshape.2") }
        }
        .frame(width: 600)
        .padding(.vertical, 8)
    }
}

/// Keys read by other parts of the app (updates, Missing Episodes).
enum AppSettingsKey {
    static let autoCheckUpdates = "updates.autoCheck"        // Bool, default true
    static let includeSpecials = "tv.includeSpecials"        // Bool, default false
}

struct Footnote: View {
    let text: String
    var body: some View {
        Text(text).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }
}

private struct GeneralSettings: View {
    @AppStorage(SettingsKey.target) private var target = MediaTarget.plex.rawValue
    @AppStorage(AppSettingsKey.autoCheckUpdates) private var autoCheckUpdates = true
    @State private var changed = false

    var body: some View {
        Form {
            Section("Optimize for") {
                Picker("Optimize for", selection: $target) {
                    ForEach(MediaTarget.allCases) { t in
                        Label(t.title, systemImage: t.symbol).tag(t.rawValue)
                    }
                }
                .pickerStyle(.radioGroup)
                .onChange(of: target) { _, _ in changed = true }
                Footnote(text: (MediaTarget(rawValue: target) ?? .plex).detail)
                Label(changed ? "Saved. Scan again (⌘R) to apply it to your library."
                              : "Changes apply the next time you scan (⌘R).",
                      systemImage: changed ? "checkmark.circle.fill" : "info.circle")
                    .font(.callout)
                    .foregroundStyle(changed ? Color.green : Color.secondary)
            }
            MediaServerSettings()
            Section("Updates") {
                Toggle("Check for updates automatically — one small request to GitHub a day", isOn: $autoCheckUpdates)
            }
        }
        .formStyle(.grouped)
    }
}

private struct DuplicateSettings: View {
    @AppStorage(SettingsKey.keepPolicy) private var keep = KeepPolicy.highest.rawValue
    @AppStorage(SettingsKey.fourK) private var fourK = FourKChoice.ask.rawValue
    @AppStorage(SettingsKey.minQuality) private var minQuality = ScanOptions.defaultMinQuality

    var body: some View {
        Form {
            Section {
                Picker("When a movie is there twice, keep", selection: $keep) {
                    ForEach(KeepPolicy.allCases) { Text($0.title).tag($0.rawValue) }
                }
                Footnote(text: (KeepPolicy(rawValue: keep) ?? .highest).explanation)
            }
            Section {
                Picker("With a 4K and a 1080p copy", selection: $fourK) {
                    ForEach(FourKChoice.allCases) { Text($0.title).tag($0.rawValue) }
                }
                Footnote(text: String(localized: "Ask me: keep the 4K copy, but list the movie under “needs a look”. Keep both: the two copies share one folder as separate versions, so phones and older TVs can play the 1080p copy without converting."))
            }
            Section {
                Picker("Minimum quality", selection: $minQuality) {
                    ForEach(ScanOptions.minQualityChoices, id: \.self) { Text("\($0)p").tag($0) }
                }
                Footnote(text: String(localized: "Movies below this are listed as very low quality. Normally 720p."))
            }
            Footnote(text: String(localized: "These choices are used the next time you scan."))
        }
        .formStyle(.grouped)
    }
}

private struct NamingSettings: View {
    @Environment(AppModel.self) private var model
    @AppStorage(SettingsKey.online) private var online = false
    @AppStorage(SettingsKey.onlineSource) private var source = OnlineSource.auto.rawValue
    @State private var tmdbKey = ""
    @State private var fanartKey = ""
    @State private var saved = false
    @State private var errorText: String?
    @AppStorage(SettingsKey.qualityTags) private var qualityTags = true
    @AppStorage(SettingsKey.idTag) private var idTag = IdTag.none.rawValue
    @AppStorage(SettingsKey.useCollections) private var useCollections = true
    @AppStorage(SettingsKey.collectionMin) private var collectionMin = 2
    @AppStorage(SettingsKey.episodeTitles) private var episodeTitles = true
    @AppStorage(SettingsKey.tvIdTag) private var tvIdTag = "none"

    var body: some View {
        Form {
            Section("Movies") {
                Toggle("Add the picture quality to names", isOn: $qualityTags)
                Footnote(text: qualityTags ? String(localized: "Example: Avatar (2009) [4K HDR]/Avatar (2009) [4K HDR].mkv") : String(localized: "Example: Avatar (2009)/Avatar (2009).mkv"))
                Picker("Movie ID in folder names", selection: $idTag) {
                    ForEach(IdTag.allCases) { Text($0.title).tag($0.rawValue) }
                }
                Footnote(text: String(localized: "Your media server matches a folder with {imdb-…} or {tmdb-…} exactly, so it never picks the wrong movie."))
                Toggle("Group series in collection folders", isOn: $useCollections)
                Stepper("Only when a series has at least \(collectionMin) movies", value: $collectionMin, in: 2...10)
                    .disabled(!useCollections)
                Footnote(text: String(localized: "Example: Harry Potter/Harry Potter and the Goblet of Fire (2005)/… Series folders keep Finder tidy; your media server builds its own collections."))
            }
            Section("TV shows") {
                Toggle("Add episode titles to file names", isOn: $episodeTitles)
                Footnote(text: episodeTitles ? String(localized: "Example: Bluey (2018) - s01e01 - Magic Xylophone.mkv") : String(localized: "Example: Bluey (2018) - s01e01.mkv"))
                Picker("TV show ID in folder names", selection: $tvIdTag) {
                    Text("None").tag("none")
                    Text("TVDB  {tvdb-12345}").tag("tvdb")
                }
                Footnote(text: String(localized: "Adds the show's TVDB number to its folder, like Bluey (2018) {tvdb-353546}. Plex, Jellyfin, Emby and Kodi then match the show exactly. Used the next time you scan."))
            }
            Section("Online") {
                Toggle("Look up movies that could not be identified", isOn: $online)
                Picker("Where to look", selection: $source) {
                    ForEach(OnlineSource.allCases) { Text($0.title).tag($0.rawValue) }
                }
                .disabled(!online)
                Footnote(text: String(localized: "Automatic uses TMDB when you have a key, and free sources (IMDb suggestions, Cinemeta, Wikidata, TVmaze) otherwise."))
            }
            Section("Your API keys (optional)") {
                SecureField("TMDB API key", text: $tmdbKey)
                SecureField("fanart.tv API key", text: $fanartKey)
                HStack {
                    Link("Get a free TMDB key", destination: URL(string: "https://www.themoviedb.org/settings/api")!)
                    Text("·").foregroundStyle(.secondary)
                    Link("Get a fanart.tv key", destination: URL(string: "https://fanart.tv/get-an-api-key/")!)
                    Spacer()
                    if saved { Label("Saved", systemImage: "checkmark").foregroundStyle(.green).font(.callout) }
                    Button("Save Keys") { save() }
                }
                if let errorText { Text(errorText).foregroundStyle(.red).font(.caption) }
                Footnote(text: String(localized: "Saved privately in config.local.json in Media Fixer's data folder. They are never put into reports."))
            }
        }
        .formStyle(.grouped)
        .onAppear(perform: load)
    }

    private func load() {
        let cfg = LocalConfig.read(home: model.home)
        tmdbKey = cfg["tmdb_api_key"] as? String ?? ""
        fanartKey = cfg["fanart_api_key"] as? String ?? ""
    }

    private func save() {
        do {
            try LocalConfig.update(home: model.home, ["tmdb_api_key": tmdbKey, "fanart_api_key": fanartKey])
            saved = true
            errorText = nil
        } catch {
            errorText = "The keys could not be saved: \(error.localizedDescription)"
        }
    }
}

private struct CheckingSettings: View {
    @Environment(AppModel.self) private var model
    @AppStorage(SettingsKey.useProbe) private var useProbe = true
    @AppStorage(SettingsKey.ffprobePath) private var ffprobePath = ""
    @AppStorage(SettingsKey.workers) private var workers = 8
    @AppStorage(AppSettingsKey.includeSpecials) private var includeSpecials = false

    var body: some View {
        Form {
            Section {
                Toggle("Check every video file with ffprobe", isOn: $useProbe)
                Footnote(text: String(localized: "Recommended. Without it, picture quality is guessed from the file names, which often lie."))
                HStack {
                    TextField("ffprobe", text: $ffprobePath, prompt: Text(model.ffprobePath ?? "Not found"))
                    Button("Choose…") { if let p = pickProgram("Choose ffprobe") { ffprobePath = p } }
                }
                .disabled(!useProbe)
                if useProbe && model.ffprobePath == nil && !model.checkingSetup {
                    Label("Media Fixer could not find ffprobe, the program that reads a video's real picture quality. Click Choose… and pick it, or turn checking off.",
                          systemImage: "exclamationmark.triangle.fill")
                        .font(.caption).foregroundStyle(.orange)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Stepper(workers == 1 ? "Check 1 file at the same time" : "Check \(workers) files at the same time", value: $workers, in: 1...16)
                Footnote(text: String(localized: "Lower it if your network drive struggles. Normally 8."))
            }
            Section("Missing episodes") {
                Toggle("Include specials in Missing Episodes", isOn: $includeSpecials)
                Footnote(text: String(localized: "Specials (season 0) are often extras that nobody collects, so they are left out unless you turn this on."))
            }
        }
        .formStyle(.grouped)
        .onChange(of: ffprobePath) { _, _ in Task { await model.checkSetup() } }
    }
}

/// Lets the user pick a program file (ffprobe, python3).
@MainActor
private func pickProgram(_ title: String) -> String? {
    let panel = NSOpenPanel()
    panel.title = title
    panel.canChooseFiles = true
    panel.canChooseDirectories = false
    panel.directoryURL = URL(fileURLWithPath: "/opt/homebrew/bin")
    return panel.runModal() == .OK ? panel.url?.path : nil
}

private struct AdvancedSettings: View {
    @Environment(AppModel.self) private var model
    @AppStorage(SettingsKey.showPreviewFirst) private var previewFirst = false
    @AppStorage(SettingsKey.pythonPath) private var pythonPath = ""
    @State private var cacheMessage: String?

    var body: some View {
        Form {
            Section("Python") {
                HStack {
                    TextField("python3", text: $pythonPath, prompt: Text(model.paths?.python.path ?? "Not found"))
                    Button("Choose…") { if let p = pickProgram("Choose python3") { pythonPath = p } }
                }
                if let p = model.paths {
                    Label("Using Python \(p.pythonVersion) at \(p.python.path)", systemImage: "checkmark.circle.fill")
                        .font(.caption).foregroundStyle(.green)
                    Footnote(text: String(localized: "Engine: \(p.engineDir.path)"))
                } else if let problem = model.setupProblem {
                    Label(problem.errorDescription ?? "", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption).foregroundStyle(.orange)
                }
                Button("Check Again") { Task { await model.checkSetup() } }
            }
            Section("Data folder") {
                LabeledContent("Location") {
                    Text(model.home.path).font(.caption.monospaced()).textSelection(.enabled).lineLimit(2)
                }
                HStack {
                    Button("Show Data Folder") { NSWorkspace.shared.activateFileViewerSelecting([model.home]) }
                    Button("Show Reports") {
                        let r = model.home.appendingPathComponent("reports")
                        try? FileManager.default.createDirectory(at: r, withIntermediateDirectories: true)
                        NSWorkspace.shared.activateFileViewerSelecting([r])
                    }
                    Button("Show Logs") {
                        NSWorkspace.shared.activateFileViewerSelecting([model.home.appendingPathComponent("logs")])
                    }
                }
            }
            Section("Cache") {
                HStack {
                    Button("Clear Cache…") { clearCache() }
                    if let cacheMessage { Text(cacheMessage).font(.caption).foregroundStyle(.secondary) }
                }
                Footnote(text: String(localized: "Media Fixer remembers files it already checked, so later scans are faster. Clearing it is safe; the next scan checks every file again. It moves the cache to the Trash."))
            }
            Section("Corrections") {
                Button("Show fixes.json") {
                    let f = model.home.appendingPathComponent("fixes.json")
                    NSWorkspace.shared.activateFileViewerSelecting([FileManager.default.fileExists(atPath: f.path) ? f : model.home])
                }
                Footnote(text: String(localized: "Hand-made corrections (right titles, series names, approved removals). Every scan uses it."))
            }
        }
        .formStyle(.grouped)
        .onChange(of: pythonPath) { _, _ in Task { await model.checkSetup() } }
    }

    private func clearCache() {
        let cache = model.home.appendingPathComponent("reports").appendingPathComponent(".cache")
        guard FileManager.default.fileExists(atPath: cache.path) else { cacheMessage = String(localized: "The cache is already empty."); return }
        let alert = NSAlert()
        alert.messageText = String(localized: "Clear the cache?")
        alert.informativeText = String(localized: "The next scan will check every video file again, which takes longer.")
        alert.addButton(withTitle: String(localized: "Clear Cache"))
        alert.addButton(withTitle: String(localized: "Cancel"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        do {
            try FileManager.default.trashItem(at: cache, resultingItemURL: nil)
            cacheMessage = String(localized: "Cleared.")
        } catch {
            cacheMessage = "Could not clear it: \(error.localizedDescription)"
        }
    }
}
