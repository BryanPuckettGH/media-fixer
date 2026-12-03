import Foundation

public enum Format {
    /// Bytes the way Finder shows them (1000-based): "1.5 GB".
    public static func bytes(_ n: Int64) -> String {
        if n <= 0 { return "0 MB" }
        let f = ByteCountFormatter()
        f.countStyle = .file
        f.allowedUnits = [.useKB, .useMB, .useGB, .useTB]
        return f.string(fromByteCount: n)
    }

    /// 5856 s -> "1 h 37 min".
    public static func duration(_ seconds: Double?) -> String? {
        guard let s = seconds, s.isFinite, s > 0 else { return nil }
        let total = Int(s.rounded())
        let h = total / 3600, m = (total % 3600) / 60
        if h > 0 { return "\(h) h \(m) min" }
        if m > 0 { return "\(m) min" }
        return "\(total) s"
    }

    /// Elapsed time on a clock: "0:42", "12:05", "1:02:03".
    public static func clock(_ seconds: TimeInterval) -> String {
        let total = max(0, Int(seconds))
        let h = total / 3600, m = (total % 3600) / 60, s = total % 60
        return h > 0 ? String(format: "%d:%02d:%02d", h, m, s) : String(format: "%d:%02d", m, s)
    }

    /// Bits per second -> "12.3 Mb/s".
    public static func bitrate(_ bps: Int64?) -> String? {
        guard let b = bps, b > 0 else { return nil }
        return String(format: "%.1f Mb/s", Double(b) / 1_000_000)
    }

    public static func titleYear(_ title: String, _ year: Int?) -> String {
        guard let y = year else { return title }
        return "\(title) (\(y))"
    }

    public static func count(_ n: Int, _ singular: String, _ plural: String? = nil) -> String {
        "\(n.formatted()) \(n == 1 ? singular : (plural ?? singular + "s"))"
    }
}

public enum SearchKey {
    /// "X-Men: Days of Future Past" -> "xmendaysoffuturepast", so "x men", "x-men"
    /// and "xmen" all find it.
    public static func make(_ parts: String?...) -> String {
        make(parts.compactMap { $0 })
    }

    public static func make(_ parts: [String]) -> String {
        let joined = parts.joined(separator: " ")
        let folded = joined.folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive], locale: nil)
        var out = String.UnicodeScalarView()
        for scalar in folded.unicodeScalars where CharacterSet.alphanumerics.contains(scalar) {
            out.append(scalar)
        }
        return String(out).lowercased()
    }

    /// True when the query matches (empty query matches everything).
    public static func matches(_ key: String, query: String) -> Bool {
        let q = make(query)
        return q.isEmpty || key.contains(q)
    }
}

/// Safe paths inside the library folder (for Trash and other direct file actions).
public enum LibraryPath {
    /// The absolute URL of `rel` inside `root`, or nil when `rel` could point
    /// anywhere else: empty, absolute, with a "." or ".." part, the library
    /// folder itself, or (after tidying the path) outside the library folder.
    public static func resolve(_ rel: String, root: String) -> URL? {
        guard !rel.isEmpty, !rel.hasPrefix("/") else { return nil }
        let parts = rel.split(separator: "/", omittingEmptySubsequences: false)
        for part in parts where part == "." || part == ".." { return nil }
        guard !parts.allSatisfy({ $0.isEmpty }) else { return nil }
        let rootURL = URL(fileURLWithPath: root, isDirectory: true).standardizedFileURL
        var rootPath = rootURL.path
        guard !root.isEmpty, root.hasPrefix("/"), rootPath != "/" else { return nil }
        while rootPath.count > 1 && rootPath.hasSuffix("/") { rootPath.removeLast() }
        let url = rootURL.appendingPathComponent(rel).standardizedFileURL
        var path = url.path
        while path.count > 1 && path.hasSuffix("/") { path.removeLast() }
        guard path != rootPath, path.hasPrefix(rootPath + "/") else { return nil }
        return URL(fileURLWithPath: path)
    }

    /// `resolve`, plus a check on disk that the folder holding the item does
    /// not lead outside the library through a symbolic link.
    public static func resolveOnDisk(_ rel: String, root: String) -> URL? {
        guard let url = resolve(rel, root: root) else { return nil }
        let realRoot = URL(fileURLWithPath: root).resolvingSymlinksInPath().standardizedFileURL.path
        let realParent = url.deletingLastPathComponent().resolvingSymlinksInPath().standardizedFileURL.path
        guard realParent == realRoot || realParent.hasPrefix(realRoot + "/") else { return nil }
        return url
    }
}
