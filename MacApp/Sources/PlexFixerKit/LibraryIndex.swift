import Foundation

// Display-ready data for the results views, computed once (off the main
// thread) from a decoded Plan. Views only filter these arrays.

public enum QualityClass: String, CaseIterable, Sendable, Identifiable, Hashable {
    case uhdHDR = "4K HDR"
    case uhd = "4K"
    case fhd = "1080p"
    case hd = "720p"
    case sd = "SD"
    case unknown = "Unknown"
    public var id: String { rawValue }
    public var order: Int { Self.allCases.firstIndex(of: self) ?? 0 }

    public static func of(_ unit: MovieUnit) -> QualityClass {
        if let p = unit.probe {
            // The file was checked: trust only what ffprobe saw.
            guard p.ok, p.tier > 0 else { return .unknown }
            switch p.tier {
            case 2160...: return (p.hdr?.isEmpty == false) ? .uhdHDR : .uhd
            case 1080..<2160: return .fhd
            case 720..<1080: return .hd
            default: return .sd
            }
        }
        // Not checked (--no-probe): guess from the names.
        let q = (unit.parsedFile?.quality ?? unit.parsedFolder?.quality ?? "").lowercased()
        if q.contains("2160") || q.contains("4k") || q.contains("uhd") { return .uhd }
        if q.contains("1080") { return .fhd }
        if q.contains("720") { return .hd }
        if q.contains("576") || q.contains("480") || q.contains("360") || q.contains("sd") { return .sd }
        return .unknown
    }
}

public struct CopyRow: Identifiable, Hashable, Sendable {
    public var id: String               // unit id
    public var folder: String
    public var path: String             // first video, relative to the library
    public var sizeBytes: Int64
    public var resolution: String       // "4K", "1080p" ... or "unknown"
    public var dimensions: String?      // "3840x1600"
    public var bitrate: String?         // "12.3 Mb/s"
    public var codec: String?
    public var hdr: String?
    public var duration: String?
    public var action: String           // keep | remove | review
    public var reason: String
    public var readable: Bool
    /// The engine's clean-up would move this copy (an automatic removal).
    public var removable: Bool
}

public struct DuplicateRow: Identifiable, Hashable, Sendable {
    public var id: String
    public var title: String
    public var year: Int?
    public var edition: String?
    public var status: String           // auto | review
    public var kind: String             // duplicate | possible
    public var flags: [String]
    public var notes: [String]          // plain-English flags
    public var reclaimBytes: Int64
    public var copies: [CopyRow]
    public var searchKey: String
    public var needsLook: Bool { status != "auto" || kind == "possible" }
    public var displayTitle: String {
        var t = Format.titleYear(title, year)
        if let e = edition, !e.isEmpty { t += " · \(e)" }
        return t
    }
}

public struct LayoutRow: Identifiable, Hashable, Sendable {
    public var id: String               // unit id
    public var title: String
    public var year: Int?
    public var edition: String?
    public var collection: String?
    public var currentFolder: String
    public var targetFolder: String
    public var currentVideoNames: [String]
    public var targetVideoNames: [String]
    public var changed: Bool
    public var missingArt: [String]
    public var notes: [String]
    public var quality: QualityClass
    public var searchKey: String
    public var keptAsIs: String?        // why the engine's tidy keeps its names, if it does
    public var displayTitle: String { Format.titleYear(title, year) }
    /// The engine's tidy would really rename this movie (unless the user unticks it).
    public var willRename: Bool { changed && keptAsIs == nil }
}

public struct LayoutGroup: Identifiable, Hashable, Sendable {
    public var id: String
    public var name: String             // collection name, or "" for single movies
    public var rows: [LayoutRow]
    public var isCollection: Bool { !name.isEmpty }
    public init(id: String, name: String, rows: [LayoutRow]) { self.id = id; self.name = name; self.rows = rows }
}

public struct CollectionMovie: Identifiable, Hashable, Sendable {
    public var id: String               // unit id
    public var title: String
    public var year: Int?
    public var quality: QualityClass
    public var posterRelpath: String?
    public var folder: String
    public var targetFolder: String?
    public var sizeBytes: Int64
}

public struct CollectionRow: Identifiable, Hashable, Sendable {
    public var id: String { name }
    public var name: String
    public var movies: [CollectionMovie]
    public var totalBytes: Int64
    public var searchKey: String
}

public struct CleanupRow: Identifiable, Hashable, Sendable {
    public var id: Int                  // index in plan.operations
    public var category: String
    public var op: String
    public var src: String
    public var dst: String?
    public var reason: String
    public var sizeBytes: Int64
    public var status: String
    public var unitId: String?
    /// The engine's clean-up (apply) would really move this item.
    public var engineWillMove: Bool
    /// Plain English when it will not.
    public var whyNot: String?
    public var isSystemFile: Bool
    public var searchKey: String
}

public struct QualityRow: Identifiable, Hashable, Sendable {
    public var id: String
    public var unitId: String
    public var title: String
    public var problem: String
    public var problemTitle: String
    public var detail: String
    public var suggestedAction: String
    public var suggestedTitle: String
    public var sizeBytes: Int64
    public var resolution: String
    public var folder: String
    public var searchKey: String
}

public struct SimpleRow: Identifiable, Hashable, Sendable {
    public var id: String
    public var title: String
    public var detail: String
    public var sizeBytes: Int64 = 0
    public var extra: [String] = []
    public var searchKey: String
    /// The movie's folder, shown under the title so repeated titles can be told apart.
    public var folder: String = ""
}

public struct QualityBucket: Identifiable, Hashable, Sendable {
    public var id: QualityClass { quality }
    public var quality: QualityClass
    public var count: Int
    public var bytes: Int64
}

public struct OverviewNumbers: Sendable, Hashable {
    public var movies = 0
    public var totalBytes: Int64 = 0
    public var totalFiles = 0
    public var freeAutoBytes: Int64 = 0
    public var freeReviewBytes: Int64 = 0
    public var duplicateGroups = 0
    public var duplicateAuto = 0
    public var duplicateReview = 0
    public var possibleGroups = 0
    public var copiesToRemove = 0
    public var lowQuality = 0
    public var junkAndSamples = 0
    public var junkLeftAlone = 0
    public var foldersToTidy = 0
    public var foldersKeptAsIs = 0
    public var collections = 0
    public var missingArt = 0
    public var needsLookup = 0
    public var probed = true
    public var createdAt: Date?
    public var freeBytes: Int64 { freeAutoBytes + freeReviewBytes }
}

public struct CleanupGroup: Identifiable, Hashable, Sendable {
    public var id: String               // category
    public var title: String
    public var explanation: String
    public var rows: [CleanupRow]
    public init(id: String, title: String, explanation: String, rows: [CleanupRow]) {
        self.id = id; self.title = title; self.explanation = explanation; self.rows = rows
    }
}

public final class LibraryIndex: @unchecked Sendable {
    public let plan: Plan
    public let unitsById: [String: MovieUnit]
    public let numbers: OverviewNumbers
    public let duplicates: [DuplicateRow]
    public let layout: [LayoutRow]
    public let layoutGroups: [LayoutGroup]
    public let collections: [CollectionRow]
    public let cleanupGroups: [CleanupGroup]
    public let quality: [QualityRow]
    public let buckets: [QualityBucket]
    public let needsLookup: [SimpleRow]
    public let missingArt: [SimpleRow]
    public let skipped: [SimpleRow]
    public let partials: [SimpleRow]
    public let errors: [SimpleRow]
    public let leftAlone: [SimpleRow]
    /// Folders that hold another movie, or a folder the scan left alone, somewhere
    /// inside them: never trashed as "the movie folder" (real example: "The Good
    /// Dinosaur (2015) 1080p/The Great Debaters (2007) 720p/").
    private let foldersHoldingOthers: Set<String>

    /// Rows the clean-up (apply) would move automatically: duplicates + clean-up.
    public var automaticCleanupCount: Int {
        cleanupGroups.reduce(0) { $0 + $1.rows.filter(\.engineWillMove).count }
            + duplicates.reduce(0) { $0 + $1.copies.filter(\.removable).count }
    }

    public static let stage1Categories: Set<String> = ["duplicate", "junk", "sample", "leftover"]
    public static let systemNames: Set<String> = [".ds_store", "thumbs.db", "desktop.ini"]

    public static func load(planURL: URL) throws -> LibraryIndex {
        LibraryIndex(plan: try Plan.load(from: planURL))
    }

    public init(plan: Plan) {
        self.plan = plan
        var units: [String: MovieUnit] = [:]
        units.reserveCapacity(plan.scan.units.count)
        for u in plan.scan.units { units[u.id] = u }
        unitsById = units
        var holding = Set<String>()
        func addAncestors(_ rel: String) {
            var parent = (rel as NSString).deletingLastPathComponent
            while !parent.isEmpty && parent != "/" && parent != "." {
                if !holding.insert(parent).inserted { break }
                parent = (parent as NSString).deletingLastPathComponent
            }
        }
        for u in plan.scan.units where !u.folderRelpath.isEmpty { addAncestors(u.folderRelpath) }
        for d in plan.scan.skippedDirs { addAncestors(d.relpath) }
        foldersHoldingOthers = holding

        func title(_ id: String) -> (String, Int?) {
            if let ident = plan.identities[id], !ident.title.isEmpty { return (ident.title, ident.year) }
            if let u = units[id] { return (u.fallbackTitle, u.parsedFolder?.year ?? u.parsedFile?.year) }
            return ((id as NSString).lastPathComponent, nil)
        }

        // --- operations the clean-up would run ------------------------------
        var dupFolders = Set<String>()
        var removableUnits = Set<String>()
        for op in plan.operations where op.op == "to_holding" && op.category == "duplicate" && op.status == "auto" {
            if let s = op.src { dupFolders.insert(s) }
            if let u = op.unitId { removableUnits.insert(u) }
        }
        func coveredByDuplicate(_ src: String) -> Bool {
            var path = src as NSString
            while true {
                let parent = path.deletingLastPathComponent
                if parent.isEmpty || parent == path as String { return false }
                if dupFolders.contains(parent) { return true }
                path = parent as NSString
            }
        }

        // --- duplicates ------------------------------------------------------
        var dups: [DuplicateRow] = []
        for g in plan.groups {
            var copies: [CopyRow] = []
            for m in g.members {
                let u = units[m.unitId]
                let p = u?.probe
                let video = u?.videos.first
                let resolution: String = {
                    if let p, p.ok, p.tierLabel != "unknown" { return p.tierLabel }
                    if let q = u?.parsedFile?.quality ?? u?.parsedFolder?.quality { return String(localized: "\(q) (from the name)") }
                    return "unknown"
                }()
                copies.append(CopyRow(
                    id: m.unitId,
                    folder: u?.folderRelpath ?? (m.unitId as NSString).deletingLastPathComponent,
                    path: video?.relpath ?? m.unitId,
                    sizeBytes: u?.videoBytes ?? 0,
                    resolution: resolution,
                    dimensions: (p?.ok == true && (p?.width ?? 0) > 0) ? "\(p!.width)x\(p!.height)" : nil,
                    bitrate: Format.bitrate(p?.bitRate),
                    codec: p?.videoCodec?.uppercased(),
                    hdr: p?.hdr,
                    duration: Format.duration(p?.durationS),
                    action: m.action,
                    reason: m.reason,
                    readable: p?.ok ?? true,
                    removable: m.action == "remove" && removableUnits.contains(m.unitId)))
            }
            let order = ["keep": 0, "remove": 1, "review": 2]
            copies.sort { (order[$0.action] ?? 3, $0.path) < (order[$1.action] ?? 3, $1.path) }
            dups.append(DuplicateRow(
                id: g.groupId, title: g.title.isEmpty ? title(g.keeperId ?? g.members.first?.unitId ?? "").0 : g.title,
                year: g.year, edition: g.edition, status: g.status, kind: g.kind, flags: g.flags,
                notes: g.flags.map(Self.flagNote), reclaimBytes: g.reclaimBytes, copies: copies,
                searchKey: SearchKey.make([g.title] + copies.map(\.path))))
        }
        dups.sort { a, b in
            if a.needsLook != b.needsLook { return !a.needsLook }
            return a.title.localizedStandardCompare(b.title) == .orderedAscending
        }
        duplicates = dups

        // --- layout ----------------------------------------------------------
        let leaveAloneReasons = Self.tidySkips(plan)
        var rows: [LayoutRow] = []
        rows.reserveCapacity(plan.layout.count)
        for item in plan.layout {
            let u = units[item.unitId]
            let current = u?.videos.map(\.name) ?? [(item.unitId as NSString).lastPathComponent]
            rows.append(LayoutRow(
                id: item.unitId, title: item.title.isEmpty ? title(item.unitId).0 : item.title,
                year: item.year, edition: item.edition, collection: item.collection,
                currentFolder: item.currentFolder, targetFolder: item.targetFolder,
                currentVideoNames: current, targetVideoNames: item.targetVideoNames,
                changed: item.changed, missingArt: item.missingArt, notes: item.notes,
                quality: u.map(QualityClass.of) ?? .unknown,
                searchKey: SearchKey.make([item.title, item.currentFolder, item.targetFolder, item.collection ?? ""]),
                keptAsIs: leaveAloneReasons[item.unitId]))
        }
        rows.sort { a, b in
            let c = a.title.localizedStandardCompare(b.title)
            if c != .orderedSame { return c == .orderedAscending }
            return (a.year ?? 0) < (b.year ?? 0)
        }
        layout = rows
        var byCollection: [String: [LayoutRow]] = [:]
        for r in rows { byCollection[r.collection ?? "", default: []].append(r) }
        var groups: [LayoutGroup] = byCollection.compactMap { name, rs in
            name.isEmpty ? nil : LayoutGroup(id: "c:" + name, name: name, rows: rs.sorted { ($0.year ?? 0, $0.title) < ($1.year ?? 0, $1.title) })
        }
        groups.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        if let singles = byCollection[""], !singles.isEmpty {
            groups.append(LayoutGroup(id: "single", name: "", rows: singles))
        }
        layoutGroups = groups

        // --- collections -----------------------------------------------------
        let layoutById = Dictionary(rows.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        var cols: [CollectionRow] = []
        for (name, ids) in plan.collections {
            var movies: [CollectionMovie] = []
            for id in ids {
                let u = units[id]
                let t = title(id)
                movies.append(CollectionMovie(
                    id: id, title: t.0, year: t.1, quality: u.map(QualityClass.of) ?? .unknown,
                    posterRelpath: u?.posterRelpath, folder: u?.folderRelpath ?? "",
                    targetFolder: layoutById[id]?.targetFolder, sizeBytes: u?.videoBytes ?? 0))
            }
            movies.sort { ($0.year ?? 9999, $0.title) < ($1.year ?? 9999, $1.title) }
            cols.append(CollectionRow(name: name, movies: movies, totalBytes: movies.reduce(0) { $0 + $1.sizeBytes },
                                      searchKey: SearchKey.make([name] + movies.map(\.title))))
        }
        cols.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        collections = cols

        // --- clean-up ----------------------------------------------------------
        var byCat: [String: [CleanupRow]] = [:]
        let shownCategories: Set<String> = ["junk", "sample", "leftover", "cleanup", "quality"]
        for op in plan.operations where shownCategories.contains(op.category) && op.op != "mkdir" {
            let src = op.src ?? op.dst ?? ""
            let base = (src as NSString).lastPathComponent.lowercased()
            let system = Self.systemNames.contains(base)
            var whyNot: String?
            if op.op != "to_holding" {
                whyNot = op.op == "rmdir_if_empty" ? String(localized: "An empty folder that is removed when it is empty.") : String(localized: "Part of the tidy-up.")
            } else if op.status != "auto" {
                whyNot = String(localized: "Needs a look: never moved automatically.")
            } else if !Self.stage1Categories.contains(op.category) {
                whyNot = String(localized: "Not part of the automatic clean-up.")
            } else if system {
                whyNot = String(localized: "Hidden system file: left alone, your Mac makes it again anyway.")
            } else if coveredByDuplicate(src) {
                whyNot = String(localized: "Goes along with a duplicate copy's folder.")
            }
            let row = CleanupRow(id: op.index, category: op.category, op: op.op, src: src, dst: op.dst,
                                 reason: op.reason, sizeBytes: op.sizeBytes, status: op.status, unitId: op.unitId,
                                 engineWillMove: whyNot == nil, whyNot: whyNot, isSystemFile: system,
                                 searchKey: SearchKey.make(src, op.reason))
            byCat[op.category, default: []].append(row)
        }
        let catInfo: [(String, String, String)] = [
            ("junk", String(localized: "Junk files"), String(localized: "Download leftovers such as www.YTS.MX.jpg or YTSProxies.com.txt, and hidden system files.")),
            ("sample", String(localized: "Sample clips"), String(localized: "Short preview clips that came with a download.")),
            ("leftover", String(localized: "Folders with no movie"), String(localized: "Folders that only hold a sample, subtitles, pictures or an info file from a copy that is gone.")),
            ("cleanup", String(localized: "Other clean-up"), String(localized: "Other things the plan would tidy away.")),
            ("quality", String(localized: "Low quality files"), String(localized: "Files the plan would move because of their quality.")),
        ]
        var cgroups: [CleanupGroup] = []
        for (cat, t, e) in catInfo {
            if let rs = byCat.removeValue(forKey: cat), !rs.isEmpty {
                cgroups.append(CleanupGroup(id: cat, title: t, explanation: e,
                                            rows: rs.sorted { ($0.isSystemFile ? 1 : 0, $0.src) < ($1.isSystemFile ? 1 : 0, $1.src) }))
            }
        }
        for (cat, rs) in byCat.sorted(by: { $0.key < $1.key }) {
            cgroups.append(CleanupGroup(id: cat, title: cat.capitalized, explanation: "", rows: rs))
        }
        cleanupGroups = cgroups

        // --- quality -----------------------------------------------------------
        quality = plan.qualityFlags.map { f in
            let u = units[f.unitId]
            let t = title(f.unitId)
            let res: String = {
                guard let p = u?.probe else { return String(localized: "not checked") }
                if p.ok, p.width > 0 { return "\(p.tierLabel) · \(p.width)x\(p.height)" }
                return p.ok ? p.tierLabel : String(localized: "can't be read")
            }()
            return QualityRow(id: f.unitId + "|" + f.problem, unitId: f.unitId, title: Format.titleYear(t.0, t.1),
                              problem: f.problem, problemTitle: Self.problemTitle(f.problem),
                              detail: Self.plainQualityDetail(f.detail, problem: f.problem),
                              suggestedAction: f.suggestedAction, suggestedTitle: Self.suggestionTitle(f.suggestedAction),
                              sizeBytes: u?.videoBytes ?? 0, resolution: res, folder: u?.folderRelpath ?? "",
                              searchKey: SearchKey.make(t.0, f.unitId))
        }

        // --- quality buckets (chart) --------------------------------------------
        var counts: [QualityClass: (Int, Int64)] = [:]
        for u in plan.scan.units {
            let q = QualityClass.of(u)
            let cur = counts[q] ?? (0, 0)
            counts[q] = (cur.0 + 1, cur.1 + u.videoBytes)
        }
        buckets = QualityClass.allCases.compactMap { q in
            guard let c = counts[q], c.0 > 0 else { return nil }
            return QualityBucket(quality: q, count: c.0, bytes: c.1)
        }

        // --- needs attention ---------------------------------------------------
        needsLookup = plan.needsLookup.map { id in
            let t = title(id)
            let u = units[id]
            return SimpleRow(id: id, title: Format.titleYear(t.0, t.1),
                             detail: u?.folderRelpath ?? id,
                             extra: plan.identities[id]?.notes ?? [],
                             searchKey: SearchKey.make(t.0, id),
                             folder: u?.folderRelpath ?? (id as NSString).deletingLastPathComponent)
        }
        missingArt = rows.filter { !$0.missingArt.isEmpty }.map {
            SimpleRow(id: $0.id, title: $0.displayTitle, detail: $0.currentFolder, extra: Self.artChips($0.missingArt),
                      searchKey: $0.searchKey, folder: $0.currentFolder)
        }
        skipped = plan.scan.skippedDirs.map {
            SimpleRow(id: $0.relpath, title: $0.relpath, detail: Self.skipReason($0.reason), sizeBytes: $0.sizeBytes,
                      extra: $0.fileCount > 0 ? [$0.fileCount == 1 ? String(localized: "1 file")
                                                  : String(localized: "\($0.fileCount.formatted()) files")] : [],
                      searchKey: SearchKey.make($0.relpath))
        }
        partials = plan.scan.partialDownloads.map {
            SimpleRow(id: $0.relpath, title: $0.name, detail: ($0.relpath as NSString).deletingLastPathComponent,
                      sizeBytes: max($0.size, 0), searchKey: SearchKey.make($0.relpath))
        }
        errors = plan.scan.errors.enumerated().map { i, e in SimpleRow(id: "e\(i)", title: e, detail: "", searchKey: SearchKey.make(e)) }
        // A movie that needs a look-up is listed there, not here too (the tidy
        // still keeps its names: see tidySkips).
        let lookupIds = Set(plan.needsLookup)
        leftAlone = leaveAloneReasons.filter { !lookupIds.contains($0.key) }.sorted { $0.key < $1.key }.map { id, why in
            let t = title(id)
            let folder = units[id]?.folderRelpath ?? (id as NSString).deletingLastPathComponent
            return SimpleRow(id: id, title: Format.titleYear(t.0, t.1), detail: String(localized: "Keeps its names: \(why)"),
                             extra: [folder], searchKey: SearchKey.make(t.0, id), folder: folder)
        }

        // --- numbers -----------------------------------------------------------
        var n = OverviewNumbers()
        let s = plan.summary
        n.movies = s["movies"]?.int ?? s["units"]?.int ?? plan.scan.units.count
        n.totalBytes = s["total_bytes"]?.int64 ?? plan.scan.totalBytes
        n.totalFiles = s["total_files"]?.int ?? plan.scan.totalFiles
        n.freeAutoBytes = s["free_auto_bytes"]?.int64 ?? 0
        n.freeReviewBytes = s["free_review_bytes"]?.int64 ?? 0
        n.duplicateGroups = s["duplicate_groups"]?.int ?? dups.filter { $0.kind == "duplicate" }.count
        n.duplicateAuto = s["duplicate_auto"]?.int ?? dups.filter { !$0.needsLook }.count
        n.duplicateReview = s["duplicate_review"]?.int ?? dups.filter { $0.needsLook }.count
        n.possibleGroups = s["possible_groups"]?.int ?? dups.filter { $0.kind == "possible" }.count
        n.copiesToRemove = s["copies_to_remove"]?.int ?? 0
        n.lowQuality = s["low_quality_movies"]?.int ?? Set(plan.qualityFlags.map(\.unitId)).count
        // What the engine would really do (its own summary also counts things it leaves alone).
        n.junkAndSamples = cgroups.reduce(0) { $0 + $1.rows.filter(\.engineWillMove).count }
        n.junkLeftAlone = cgroups.reduce(0) { $0 + $1.rows.filter { !$0.engineWillMove }.count }
        n.foldersToTidy = rows.filter(\.willRename).count
        n.foldersKeptAsIs = rows.filter { $0.changed && !$0.willRename }.count
        n.collections = s["collections"]?.int ?? plan.collections.count
        n.missingArt = s["missing_art_movies"]?.int ?? missingArt.count
        n.needsLookup = s["needs_lookup"]?.int ?? plan.needsLookup.count
        n.probed = s["probed"]?.bool ?? true
        n.createdAt = DateParsing.parse(plan.createdAt)
        numbers = n
    }

    /// What to move to the Trash for a unit id: the movie folder when the movie has
    /// a folder of its own, otherwise every video of the movie (all parts, cd1/cd2 ...).
    /// An id that is not a movie (a skipped folder, a partial download) comes back as is.
    public func filePaths(forUnit id: String) -> [String] {
        guard let u = unitsById[id] else { return [id] }
        if let folder = ownFolder(u) { return [folder] }
        let videos = u.videos.map(\.relpath).filter { !$0.isEmpty }
        return videos.isEmpty ? [id] : videos
    }

    /// Paths for several unit ids, without repeats, in a stable order.
    public func filePaths(forUnits ids: some Sequence<String>) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for id in ids.sorted() {
            for p in filePaths(forUnit: id) where seen.insert(p).inserted { out.append(p) }
        }
        return out
    }

    /// True when filePaths(forUnit:) is the movie's own folder.
    public func trashesFolder(forUnit id: String) -> Bool {
        guard let u = unitsById[id] else { return false }
        return ownFolder(u) != nil
    }

    /// The movie's folder when nothing else lives in it (never the library itself,
    /// never a folder that holds another movie or a left-alone folder inside it).
    private func ownFolder(_ u: MovieUnit) -> String? {
        let folder = u.folderRelpath
        guard !u.sharedFolder, !folder.isEmpty, folder != ".", !folder.hasPrefix("/"),
              !folder.split(separator: "/").contains(".."),
              !foldersHoldingOthers.contains(folder) else { return nil }
        // The videos must really be inside it.
        guard !u.videos.isEmpty, u.videos.allSatisfy({ $0.relpath.hasPrefix(folder + "/") }) else { return nil }
        return folder
    }

    public func displayTitle(unitId: String) -> String {
        if let i = plan.identities[unitId], !i.title.isEmpty { return Format.titleYear(i.title, i.year) }
        return unitsById[unitId]?.fallbackTitle ?? (unitId as NSString).lastPathComponent
    }

    // MARK: what the engine's tidy leaves alone (mirror of plexfixer/tidy.py tidy_skips)

    /// unit id -> why that movie keeps its current names when tidy runs.
    public static func tidySkips(_ plan: Plan) -> [String: String] {
        var skips: [String: String] = [:]
        func setDefault(_ key: String?, _ why: String) {
            guard let key, !key.isEmpty, skips[key] == nil else { return }
            skips[key] = why
        }
        for uid in plan.needsLookup { skips[uid] = String(localized: "it needs an online lookup first") }
        for g in plan.groups where g.status != "auto" {
            for m in g.members { setDefault(m.unitId, String(localized: "it still has a repeat copy to decide on")) }
        }
        for op in plan.operations where op.op == "move" && op.status != "auto" {
            setDefault(op.unitId, String(localized: "Media Fixer is not sure which movie this is"))
        }
        if let la = plan.summary["fixes"]?["leave_alone"]?.object {
            for (k, v) in la.sorted(by: { $0.key < $1.key }) { setDefault(k, v.string ?? String(localized: "left alone in fixes.json")) }
        }
        for (uid, ident) in plan.identities.sorted(by: { $0.key < $1.key }) where ident.source != "fix" {
            guard let year = ident.year else { continue }
            let found = yearsInName(uid)
            if !found.isEmpty && !found.contains(year) {
                setDefault(uid, String(localized: "its name says \(found.sorted().map(String.init).joined(separator: "/")) but the movie found is from \(String(year))"))
            }
        }
        return skips
    }

    private static let yearRegex = try! NSRegularExpression(pattern: "(?<!\\d)(19[0-9]{2}|20[0-9]{2})(?!\\d)")

    /// Years written in the last two parts of a unit id (folder and file name).
    static func yearsInName(_ uid: String) -> Set<Int> {
        let parts = uid.components(separatedBy: "/")
        let names = parts.count > 1 ? Array(parts.suffix(2)) : parts
        var out = Set<Int>()
        for name in names {
            let ns = name as NSString
            for m in yearRegex.matches(in: name, range: NSRange(location: 0, length: ns.length)) {
                if let y = Int(ns.substring(with: m.range(at: 1))) { out.insert(y) }
            }
        }
        return out
    }

    // MARK: plain-English labels

    public static func flagNote(_ flag: String) -> String {
        switch flag {
        case "4k_and_1080p": return String(localized: "You have a 4K and a 1080p copy.")
        case "duration_mismatch", "duration_differs": return String(localized: "The copies have different lengths; one may be a different cut.")
        case "tie": return String(localized: "The copies are almost the same quality.")
        case "unreadable_member": return String(localized: "One copy could not be read.")
        case "approved": return String(localized: "You approved this removal by hand (fixes.json).")
        case "name_only", "name_match": return String(localized: "Matched by name only, not by an info file.")
        case "different_editions": return String(localized: "The copies may be different editions.")
        case "not_probed": return String(localized: "Not Probed")
        default: return flag.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    public static func problemTitle(_ p: String) -> String {
        switch p {
        case "very_low_resolution": return String(localized: "Very low resolution")
        case "unreadable": return String(localized: "Can't be played")
        case "no_video_stream": return String(localized: "No picture in the file")
        case "tiny_video": return String(localized: "Very small file")
        case "suspected_sample": return String(localized: "Looks like a sample clip")
        default: return p.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    /// ffprobe's own words ("could not be read: Invalid data found when processing
    /// input") in plain English.
    public static let damagedFileText = String(localized: "The file is damaged or incomplete. Try playing it; if it won't play, find another copy.")

    public static func plainQualityDetail(_ detail: String, problem: String) -> String {
        guard problem == "unreadable" else { return detail }
        let d = detail.trimmingCharacters(in: .whitespaces).lowercased()
        if d.hasPrefix("could not be read") || d.contains("invalid data found") || d.contains("moov atom not found")
            || d.contains("end of file") || d.contains("error opening input") || d.isEmpty {
            return damagedFileText
        }
        return detail
    }

    /// Every kind of picture the scan looks for (mirror of plexfixer/models.py WANTED_ART).
    public static let artTypes: [String] = ["poster", "fanart", "banner", "clearart", "clearlogo", "discart", "landscape"]

    public static func artName(_ t: String) -> String {
        switch t {
        case "fanart": return String(localized: "fan art")
        case "clearart": return String(localized: "clear art")
        case "clearlogo": return String(localized: "clear logo")
        case "discart": return String(localized: "disc art")
        case "poster": return String(localized: "poster")
        case "banner": return String(localized: "banner")
        case "landscape": return String(localized: "landscape")
        default: return t.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: "-", with: " ")
        }
    }

    /// Chips for a movie's missing pictures: one "Missing all pictures" when none are there.
    public static func artChips(_ missing: [String]) -> [String] {
        if Set(artTypes).isSubset(of: Set(missing)) { return [String(localized: "Missing all pictures")] }
        return missing.map(artName)
    }

    public static func suggestionTitle(_ s: String) -> String {
        switch s {
        case "remove": return String(localized: "Remove")
        case "replace": return String(localized: "Find a better copy")
        default: return String(localized: "Have a look")
        }
    }

    public static func skipReason(_ r: String) -> String {
        switch r {
        case "tinyMediaManager trash": return String(localized: "tinyMediaManager's trash folder (never touched)")
        case "download folder": return String(localized: "Unfinished downloads (never touched)")
        case "hidden": return String(localized: "Hidden folder (never touched)")
        default: return r.isEmpty ? String(localized: "Left alone") : r.prefix(1).uppercased() + r.dropFirst()
        }
    }
}

/// Display data for a TV plan.
public final class TVIndex: @unchecked Sendable {
    public let plan: TVPlan
    public let shows: [TVShow]
    public let searchKeys: [String: String]
    public let renameCount: Int
    public let holdCount: Int
    public let holdBytes: Int64
    public let reviewCount: Int

    public init(plan: TVPlan) {
        self.plan = plan
        shows = plan.shows.sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
        var keys: [String: String] = [:]
        for s in shows { keys[s.id] = SearchKey.make([s.title] + s.currentFolders) }
        searchKeys = keys
        renameCount = plan.operations.filter { $0.op == "move" }.count
        let holds = plan.operations.filter { $0.op == "to_holding" }
        holdCount = holds.filter { $0.status == "auto" }.count
        holdBytes = holds.filter { $0.status == "auto" }.reduce(0) { $0 + $1.sizeBytes }
        reviewCount = plan.operations.filter { $0.status == "review" }.count
    }

    public static func load(planURL: URL) throws -> TVIndex {
        TVIndex(plan: try TVPlan.load(from: planURL))
    }
}
