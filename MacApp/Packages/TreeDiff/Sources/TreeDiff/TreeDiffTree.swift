import Foundation

// The "after" tree, built once from the change list. Everything here is plain data so the
// view can flatten it into rows quickly (20,000+ items).

enum TreeDiffFileType: UInt8, Hashable, Sendable {
    case folder, video, subtitle, artwork, info, text, audio, other

    var symbol: String {
        switch self {
        case .folder: return "folder.fill"
        case .video: return "film"
        case .subtitle: return "captions.bubble"
        case .artwork: return "photo"
        case .info: return "doc.text"
        case .text: return "doc.plaintext"
        case .audio: return "music.note"
        case .other: return "doc"
        }
    }

    var spokenName: String {
        switch self {
        case .folder: return "folder"
        case .video: return "video"
        case .subtitle: return "subtitles"
        case .artwork: return "artwork"
        case .info: return "info file"
        case .text: return "text file"
        case .audio: return "audio"
        case .other: return "file"
        }
    }

    private static let table: [String: TreeDiffFileType] = {
        var t: [String: TreeDiffFileType] = [:]
        for e in ["mkv", "mp4", "m4v", "avi", "mov", "wmv", "ts", "m2ts", "mts", "mpg", "mpeg", "webm",
                  "flv", "vob", "divx", "3gp", "ogv", "iso", "rmvb", "asf", "mk3d"] { t[e] = .video }
        for e in ["srt", "sub", "idx", "ass", "ssa", "vtt", "sup", "smi", "ttml", "dfxp"] { t[e] = .subtitle }
        for e in ["jpg", "jpeg", "png", "webp", "gif", "bmp", "tbn", "heic", "tif", "tiff"] { t[e] = .artwork }
        for e in ["nfo", "xml"] { t[e] = .info }
        for e in ["txt", "md", "rtf", "url", "html", "htm", "log", "website", "ini", "db"] { t[e] = .text }
        for e in ["mp3", "m4a", "flac", "aac", "wav", "ogg", "opus", "ac3", "dts", "mka"] { t[e] = .audio }
        for e in ["exe", "lnk", "zip", "rar", "7z", "par2", "sfv", "md5", "torrent", "part", "bat", "cmd"] { t[e] = .other }
        return t
    }()

    static func of(fileName name: String) -> TreeDiffFileType {
        guard let ext = TreeDiffPaths.fileExtension(name) else { return .other }
        return table[ext.lowercased()] ?? .other
    }

    /// Best guess for a path that has no children and no explicit `isFolder`.
    static func looksLikeFile(_ name: String) -> Bool {
        guard let ext = TreeDiffPaths.fileExtension(name) else { return false }
        if table[ext.lowercased()] != nil { return true }
        guard (2...4).contains(ext.count) else { return false }
        return ext.allSatisfy { $0.isLetter || $0.isNumber } && ext.contains { $0.isLetter }
    }
}

enum TreeDiffPaths {
    static func normalize(_ path: String) -> String {
        if path.isEmpty { return "" }
        if !path.hasPrefix("/"), !path.hasSuffix("/"), !path.contains("//"), !path.hasPrefix("./") { return path }
        return path.split(separator: "/", omittingEmptySubsequences: true)
            .filter { $0 != "." }
            .joined(separator: "/")
    }

    static func parent(_ path: String) -> String {
        guard let slash = path.lastIndex(of: "/") else { return "" }
        return String(path[..<slash])
    }

    static func lastComponent(_ path: String) -> String {
        guard let slash = path.lastIndex(of: "/") else { return path }
        return String(path[path.index(after: slash)...])
    }

    static func fileExtension(_ name: String) -> Substring? {
        guard let dot = name.lastIndex(of: "."), dot != name.startIndex else { return nil }
        let ext = name[name.index(after: dot)...]
        guard !ext.isEmpty, ext.count <= 5, !ext.contains(" ") else { return nil }
        return ext
    }

    private static let foldOptions: String.CompareOptions = [.caseInsensitive, .diacriticInsensitive, .widthInsensitive]

    private enum FoldClass { case drop, separator, keep }

    private static func foldClass(_ scalar: Unicode.Scalar) -> FoldClass {
        switch scalar {
        case "'", "\u{2019}", "\u{2018}", "`":
            return .drop
        case ".", "_", "-", "(", ")", "[", "]", "{", "}", ",", ":", ";", "/", "\u{2013}", "\u{2014}", " ", "\t", "\n":
            return .separator
        default:
            return .keep
        }
    }

    /// Lower-cases, strips accents and turns punctuation into spaces, so that
    /// "harry potter" matches "Harry.Potter.and.the..." and "amelie" matches "Amélie".
    static func searchFold(_ text: String) -> String {
        let folded = text.folding(options: foldOptions, locale: nil)
        var out = String.UnicodeScalarView()
        var lastWasSpace = true
        for scalar in folded.unicodeScalars {
            switch foldClass(scalar) {
            case .drop:
                continue
            case .separator:
                if !lastWasSpace { out.append(" "); lastWasSpace = true }
            case .keep:
                out.append(scalar)
                lastWasSpace = false
            }
        }
        if lastWasSpace, let last = out.last, last == " " { out.removeLast() }
        return String(out)
    }

    /// The parts of `text` that the (already folded) search words match, folded the same
    /// way as ``searchFold(_:)`` so "potter" lights up "Potter" in "Harry.Potter.2001".
    /// Only called for rows on screen while searching.
    static func matchRanges(in text: String, words: [String]) -> [Range<String.Index>] {
        guard !words.isEmpty, !text.isEmpty else { return [] }
        var folded: [Unicode.Scalar] = []
        var owners: [Range<String.Index>] = []
        folded.reserveCapacity(text.utf8.count)
        owners.reserveCapacity(text.utf8.count)
        var lastWasSpace = true
        var i = text.startIndex
        while i < text.endIndex {
            let next = text.index(after: i)
            for scalar in String(text[i..<next]).folding(options: foldOptions, locale: nil).unicodeScalars {
                switch foldClass(scalar) {
                case .drop:
                    continue
                case .separator:
                    if !lastWasSpace { folded.append(" "); owners.append(i..<next); lastWasSpace = true }
                case .keep:
                    folded.append(scalar); owners.append(i..<next); lastWasSpace = false
                }
            }
            i = next
        }
        var ranges: [Range<String.Index>] = []
        for word in words {
            let needle = Array(word.unicodeScalars)
            guard !needle.isEmpty, needle.count <= folded.count else { continue }
            var s = 0
            while s + needle.count <= folded.count {
                var hit = true
                for k in 0..<needle.count where folded[s + k] != needle[k] {
                    hit = false
                    break
                }
                if hit {
                    ranges.append(owners[s].lowerBound..<owners[s + needle.count - 1].upperBound)
                    s += needle.count
                } else {
                    s += 1
                }
            }
        }
        return ranges
    }
}

struct TreeDiffNode {
    var name: String
    var path: String
    var parent: Int
    var depth: Int
    var children: [Int] = []
    var isFolder: Bool
    var changeIndex: Int = -1

    // Display, filled in by `classify`.
    var fileType: TreeDiffFileType = .other
    var kind: TreeDiffChange.Kind = .unchanged
    var wasName: String?
    /// Old parent folder (relative path, "" = top level) when the item moved.
    var movedFrom: String?
    var note: String?
    /// The folder this one replaces (old relative path), when known.
    var origin: String?
    var searchKey: String = ""

    // Totals for the whole subtree.
    var videoCount = 0
    var fileCount = 0
    var videoFolderChildren = 0
    /// Changed items in the subtree, including this one.
    var changeCount = 0
    /// Changed items strictly inside this folder, by kind.
    var newInside = 0
    var renamedInside = 0
    var movedInside = 0

    var hasChangesInside: Bool { newInside + renamedInside + movedInside > 0 }
}

struct TreeDiffRemovedItem {
    var name: String
    var path: String
    /// Old parent folder (relative path, "" = top level).
    var location: String
    var note: String?
    var fileType: TreeDiffFileType
    var isFolder: Bool
    var searchKey: String
}

struct TreeDiffTotals: Equatable {
    var created = 0
    var renamed = 0
    var moved = 0
    var removed = 0
    var videos = 0
    var files = 0
    var folders = 0
    var changed: Int { created + renamed + moved + removed }
}

struct TreeDiffTree {
    private(set) var nodes: [TreeDiffNode] = []
    private(set) var roots: [Int] = []
    private(set) var removed: [TreeDiffRemovedItem] = []
    private(set) var totals = TreeDiffTotals()
    private(set) var folderIndices: [Int] = []
    /// After-path -> node index (folders and files).
    private(set) var index: [String: Int] = [:]

    init(changes: [TreeDiffChange]) {
        let beforeN = changes.map { TreeDiffPaths.normalize($0.before) }
        let afterN = changes.map { TreeDiffPaths.normalize($0.after) }

        // 1. Every folder that existed before tidying.
        var beforeFolders = Set<String>()
        beforeFolders.reserveCapacity(changes.count)
        for b in beforeN where !b.isEmpty {
            beforeFolders.insert(b)
            var p = TreeDiffPaths.parent(b)
            while !p.isEmpty, beforeFolders.insert(p).inserted {
                p = TreeDiffPaths.parent(p)
            }
        }

        // 2. Nodes for every after-path (and the folders that hold them).
        var removedIdx: [Int] = []
        index.reserveCapacity(changes.count + changes.count / 2)
        nodes.reserveCapacity(changes.count + changes.count / 2)
        for (ci, change) in changes.enumerated() {
            if change.kind == .remove {
                removedIdx.append(ci)
                continue
            }
            let a = afterN[ci]
            guard !a.isEmpty else { continue }
            let comps = a.split(separator: "/", omittingEmptySubsequences: true)
            var parent = -1
            var path = ""
            for k in 0..<(comps.count - 1) {
                path = k == 0 ? String(comps[0]) : path + "/" + comps[k]
                if let existing = index[path] {
                    nodes[existing].isFolder = true
                    parent = existing
                } else {
                    parent = addNode(name: String(comps[k]), path: path, parent: parent, depth: k, isFolder: true)
                    index[path] = parent
                }
            }
            if let existing = index[a], nodes[existing].changeIndex < 0 {
                nodes[existing].changeIndex = ci
                if change.isFolder == true { nodes[existing].isFolder = true }
            } else {
                let name = String(comps[comps.count - 1])
                let folder = change.isFolder ?? !TreeDiffFileType.looksLikeFile(name)
                let ni = addNode(name: name, path: a, parent: parent, depth: comps.count - 1, isFolder: folder)
                nodes[ni].changeIndex = ci
                if index[a] == nil { index[a] = ni }
            }
        }

        // 3. Finder order: folders first, then names with localizedStandardCompare
        //    ("Part 2" before "Part 10", accents and case handled like Finder).
        sortChildren()

        // 4. Where did each new folder come from? (A new folder whose files all came out of
        //    one old folder that disappears is really that old folder, renamed or moved.)
        inferOrigins(changes: changes, beforeN: beforeN, beforeFolders: beforeFolders)

        // 5. What to show on every row. Parents always have lower indices than their
        //    children, so one forward pass sees each parent before its children.
        for i in nodes.indices {
            classify(i, changes: changes, beforeN: beforeN, beforeFolders: beforeFolders)
        }

        // 6. Subtree totals, children before parents.
        for i in nodes.indices.reversed() {
            let n = nodes[i]
            if n.isFolder {
                folderIndices.append(i)
                totals.folders += 1
            } else {
                nodes[i].fileCount += 1
                totals.files += 1
                if n.fileType == .video {
                    nodes[i].videoCount += 1
                    totals.videos += 1
                }
            }
            switch n.kind {
            case .create: totals.created += 1; nodes[i].changeCount += 1
            case .rename: totals.renamed += 1; nodes[i].changeCount += 1
            case .move: totals.moved += 1; nodes[i].changeCount += 1
            case .remove, .unchanged: break
            }
            let p = n.parent
            guard p >= 0 else { continue }
            let child = nodes[i]
            nodes[p].fileCount += child.fileCount
            nodes[p].videoCount += child.videoCount
            nodes[p].changeCount += child.changeCount
            nodes[p].newInside += child.newInside + (child.kind == .create ? 1 : 0)
            nodes[p].renamedInside += child.renamedInside + (child.kind == .rename ? 1 : 0)
            nodes[p].movedInside += child.movedInside + (child.kind == .move ? 1 : 0)
            if child.isFolder, child.videoCount > 0 { nodes[p].videoFolderChildren += 1 }
        }
        folderIndices.reverse()

        // 7. The holding-folder group.
        removed.reserveCapacity(removedIdx.count)
        for ci in removedIdx {
            let change = changes[ci]
            let path = beforeN[ci].isEmpty ? afterN[ci] : beforeN[ci]
            guard !path.isEmpty else { continue }
            let name = TreeDiffPaths.lastComponent(path)
            let folder = change.isFolder ?? !TreeDiffFileType.looksLikeFile(name)
            removed.append(TreeDiffRemovedItem(
                name: name,
                path: path,
                location: TreeDiffPaths.parent(path),
                note: change.note,
                fileType: folder ? .folder : TreeDiffFileType.of(fileName: name),
                isFolder: folder,
                searchKey: TreeDiffPaths.searchFold(name + " " + (change.note ?? ""))))
        }
        removed.sort { $0.path.localizedStandardCompare($1.path) == .orderedAscending }
        totals.removed = removed.count
    }

    // MARK: - Steps

    private mutating func addNode(name: String, path: String, parent: Int, depth: Int, isFolder: Bool) -> Int {
        let ni = nodes.count
        nodes.append(TreeDiffNode(name: name, path: path, parent: parent, depth: depth, isFolder: isFolder))
        if parent >= 0 { nodes[parent].children.append(ni) } else { roots.append(ni) }
        return ni
    }

    private mutating func sortChildren() {
        let names: [NSString] = nodes.map { $0.name as NSString }
        let folders: [Bool] = nodes.map(\.isFolder)
        func inOrder(_ a: Int, _ b: Int) -> Bool {
            if folders[a] != folders[b] { return folders[a] }
            switch names[a].localizedStandardCompare(names[b] as String) {
            case .orderedAscending: return true
            case .orderedDescending: return false
            case .orderedSame: return a < b
            }
        }
        roots.sort(by: inOrder)
        for i in nodes.indices where nodes[i].children.count > 1 {
            nodes[i].children.sort(by: inOrder)
        }
    }

    private mutating func inferOrigins(changes: [TreeDiffChange], beforeN: [String], beforeFolders: Set<String>) {
        var candidate: [Int: String] = [:]
        var claims: [String: Int] = [:]
        for i in nodes.indices where nodes[i].isFolder {
            let n = nodes[i]
            if n.changeIndex >= 0 {
                let c = changes[n.changeIndex]
                switch c.kind {
                case .rename, .move:
                    if !beforeN[n.changeIndex].isEmpty {
                        nodes[i].origin = beforeN[n.changeIndex]
                        continue
                    }
                case .unchanged:
                    continue
                case .create, .remove:
                    break
                }
            }
            if beforeFolders.contains(n.path) { continue }

            var videoOrigins = Set<String>()
            var counts: [String: Int] = [:]
            var total = 0
            for c in n.children where !nodes[c].isFolder && nodes[c].changeIndex >= 0 {
                let ci = nodes[c].changeIndex
                let k = changes[ci].kind
                guard k == .move || k == .rename, !beforeN[ci].isEmpty else { continue }
                let from = TreeDiffPaths.parent(beforeN[ci])
                counts[from, default: 0] += 1
                total += 1
                if TreeDiffFileType.of(fileName: nodes[c].name) == .video { videoOrigins.insert(from) }
            }
            var pick: String?
            if videoOrigins.count == 1 {
                pick = videoOrigins.first
            } else if videoOrigins.isEmpty, let best = counts.max(by: { $0.value < $1.value }), best.value * 2 > total {
                pick = best.key
            }
            guard let origin = pick, !origin.isEmpty, origin != n.path, index[origin] == nil else { continue }
            candidate[i] = origin
            claims[origin, default: 0] += 1
        }
        for (i, origin) in candidate where claims[origin] == 1 {
            nodes[i].origin = origin
        }
    }

    /// The old folder that this after-folder stands for ("" is the top level, nil = brand new).
    private func effectiveOrigin(_ i: Int, beforeFolders: Set<String>) -> String? {
        if i < 0 { return "" }
        if let o = nodes[i].origin { return o }
        if beforeFolders.contains(nodes[i].path) { return nodes[i].path }
        return nil
    }

    private mutating func classify(_ i: Int, changes: [TreeDiffChange], beforeN: [String], beforeFolders: Set<String>) {
        let n = nodes[i]
        let change: TreeDiffChange? = n.changeIndex >= 0 ? changes[n.changeIndex] : nil
        var kind: TreeDiffChange.Kind = .unchanged
        var wasName: String?
        var movedFrom: String?

        func relate(oldPath: String) {
            let oldParent = TreeDiffPaths.parent(oldPath)
            let oldName = TreeDiffPaths.lastComponent(oldPath)
            let renamed = oldName != n.name
            if effectiveOrigin(n.parent, beforeFolders: beforeFolders) == oldParent {
                kind = renamed ? .rename : .unchanged
            } else {
                kind = .move
                movedFrom = oldParent
            }
            if renamed { wasName = oldName }
        }

        if n.isFolder {
            nodes[i].fileType = .folder
            if change?.kind == .unchanged {
                kind = .unchanged
            } else if let origin = n.origin {
                relate(oldPath: origin)
            } else if !beforeFolders.contains(n.path) {
                kind = .create
            }
        } else {
            nodes[i].fileType = TreeDiffFileType.of(fileName: n.name)
            if let change {
                switch change.kind {
                case .create: kind = .create
                case .unchanged, .remove: kind = .unchanged
                case .rename, .move:
                    let b = beforeN[n.changeIndex]
                    if b.isEmpty { kind = change.kind } else { relate(oldPath: b) }
                }
            }
        }
        nodes[i].kind = kind
        nodes[i].wasName = wasName
        nodes[i].movedFrom = movedFrom
        nodes[i].note = change?.note
        nodes[i].searchKey = TreeDiffPaths.searchFold(n.name + " " + (wasName ?? "") + " " + (change?.note ?? ""))
    }
}
