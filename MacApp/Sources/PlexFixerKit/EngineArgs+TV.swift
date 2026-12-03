import Foundation

// TV-only engine commands added in 2.1: the missing-episodes report and a TV apply
// that can carry the user's approvals of "Need a look" items.
extension EngineArgs {
    /// `-B -m plexfixer.episodes_missing <tv report dir> --json-progress --cache-dir DIR [--include-specials]`
    ///
    /// Read-only for the library: it writes `missing-episodes.json` next to `tv-plan.json`.
    /// Exit 1 means TVmaze could not be reached (the report is still written).
    public static func missingEpisodes(report: String, cacheDir: String, includeSpecials: Bool = false) -> [String] {
        var a = ["-B", "-m", "plexfixer.episodes_missing", report, "--json-progress", "--cache-dir", cacheDir]
        if includeSpecials { a.append("--include-specials") }
        return a
    }

    /// `-B -m plexfixer.tv apply <report> [--approve FILE] [--exclude FILE] --yes --json-progress`
    ///
    /// `approveFile` is a JSON list of episode ids or `src` paths of "review" items the
    /// user approved; without it the engine never touches a "review" item.
    public static func tvApply(report: String, excludeFile: String?, approveFile: String?) -> [String] {
        var a = ["-B", "-m", LibraryType.tv.module, "apply", report]
        if let approveFile { a += ["--approve", approveFile] }
        if let excludeFile { a += ["--exclude", excludeFile] }
        a += ["--yes", "--json-progress"]
        return a
    }

    /// Where the app keeps TVmaze answers: `<home>/cache/tvmaze`.
    public static func tvmazeCacheDir(home: URL) -> URL {
        home.appendingPathComponent("cache", isDirectory: true).appendingPathComponent("tvmaze", isDirectory: true)
    }
}
