import Foundation

/// The `plexfixer.intake` command lines ("Add New Downloads").
/// The naming flags come from the same ScanOptions as `movieScan`, so a new
/// movie gets exactly the names a scan + tidy of the library would give it.
extension EngineArgs {
    public static let intakeModule = "plexfixer.intake"

    /// `-B -m plexfixer.intake scan <downloads> --library <movies> --out <dir> --json-progress ...`
    public static func intakeScan(downloads: String, library: String, out: String?, options o: ScanOptions,
                                  ffprobe: String?, noProbe: Bool = false) -> [String] {
        var a = ["-B", "-m", intakeModule, "scan", downloads, "--library", library]
        if let out { a += ["--out", out] }
        if noProbe || !o.useProbe || ffprobe == nil {
            a.append("--no-probe")
        } else if let ffprobe {
            a += ["--ffprobe", ffprobe]
        }
        if o.workers != 8 { a += ["--workers", String(o.workers)] }
        if o.minQuality != ScanOptions.engineMinQuality { a += ["--min-quality", String(o.minQuality)] }
        if o.target != .plex { a += ["--target", o.target.rawValue] }
        if !o.qualityTags { a.append("--no-quality-tags") }
        if o.idTag != .none { a += ["--id-tag", o.idTag.rawValue] }
        if !o.useCollections {
            a.append("--no-collections")
        } else if o.collectionMin != 2 {
            a += ["--collection-min", String(max(2, o.collectionMin))]
        }
        a.append("--json-progress")
        return a
    }

    /// `-B -m plexfixer.intake apply <report> [--yes] [--include F] [--exclude F] --json-progress`
    public static func intakeApply(report: String, yes: Bool, includeFile: String?, excludeFile: String?) -> [String] {
        var a = ["-B", "-m", intakeModule, "apply", report]
        if yes { a.append("--yes") }
        if let includeFile { a += ["--include", includeFile] }
        if let excludeFile { a += ["--exclude", excludeFile] }
        a.append("--json-progress")
        return a
    }

    /// `-B -m plexfixer.intake undo <run dir> [--yes] --json-progress`
    public static func intakeUndo(runDir: String, yes: Bool = true) -> [String] {
        var a = ["-B", "-m", intakeModule, "undo", runDir]
        if yes { a.append("--yes") }
        a.append("--json-progress")
        return a
    }
}
