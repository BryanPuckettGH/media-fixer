import Foundation

/// Command lines for the library tools: Library Stats (insights), the deep check for
/// damaged videos (health) and moving TV shows out of the movie folder (split).
extension EngineArgs {
    /// `-B -m plexfixer.insights <report dir> --json-progress` (read-only; writes insights.json).
    public static func insights(report: String) -> [String] {
        ["-B", "-m", "plexfixer.insights", report, "--json-progress"]
    }

    /// The default number of videos checked at the same time (more only slows network drives).
    public static let healthWorkers = 2

    /// `-B -m plexfixer.health check <report dir> --json-progress --workers 2 [--ffmpeg P]`
    /// (read-only; writes health.json in the report folder; exit 3 = ffmpeg missing).
    public static func healthCheck(report: String, workers: Int = healthWorkers, ffmpeg: String?) -> [String] {
        var a = ["-B", "-m", "plexfixer.health", "check", report, "--json-progress",
                 "--workers", String(max(1, workers))]
        if let ffmpeg, !ffmpeg.isEmpty { a += ["--ffmpeg", ffmpeg] }
        return a
    }

    /// `-B -m plexfixer.split scan <movies> --tv-dest <tv> --out <dir> --json-progress` (changes nothing).
    public static func splitScan(movies: String, tvDest: String, out: String) -> [String] {
        ["-B", "-m", "plexfixer.split", "scan", movies, "--tv-dest", tvDest, "--out", out, "--json-progress"]
    }

    /// `-B -m plexfixer.split apply <report> [--yes] [--exclude F] [--include F] --json-progress`.
    /// Without `yes` the engine only previews.
    public static func splitApply(report: String, yes: Bool, excludeFile: String? = nil,
                                  includeFile: String? = nil) -> [String] {
        var a = ["-B", "-m", "plexfixer.split", "apply", report]
        if yes { a.append("--yes") }
        if let excludeFile { a += ["--exclude", excludeFile] }
        if let includeFile { a += ["--include", includeFile] }
        a.append("--json-progress")
        return a
    }

    /// `-B -m plexfixer.split undo <run dir> --yes --json-progress`.
    public static func splitUndo(runDir: String, yes: Bool = true) -> [String] {
        var a = ["-B", "-m", "plexfixer.split", "undo", runDir]
        if yes { a.append("--yes") }
        a.append("--json-progress")
        return a
    }

    /// A new, unused `<home>/reports/<stamp> split` folder for a split scan.
    public static func splitReportDir(home: URL, date: Date = Date(),
                                      exists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }) -> URL {
        let reports = home.appendingPathComponent("reports")
        let stamp = DateParsing.folderStamp(date)
        var url = reports.appendingPathComponent("\(stamp) split")
        var n = 2
        while exists(url.path) {
            url = reports.appendingPathComponent("\(stamp)_\(n) split")
            n += 1
        }
        return url
    }
}
