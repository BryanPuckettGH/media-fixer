import Foundation
import SwiftUI

/// One visible line of the list. Flat, so the list never recurses through views.
struct TreeDiffRow: Identifiable, Equatable {
    enum Content: Equatable {
        case node(Int)
        case holdingHeader
        case removed(Int)
    }

    let id: Int
    let content: Content
    let depth: Int
    let isExpanded: Bool
    /// Shown only to give context (an unchanged folder above a change, or a folder above
    /// a search match): drawn a little quieter.
    let isContext: Bool

    static let holdingHeaderID = -1
    static func removedID(_ j: Int) -> Int { -2 - j }
}

/// Owns the tree (built once), the open/closed state, the search and the filter, and
/// turns them into a flat array of rows.
@MainActor
final class TreeDiffModel: ObservableObject {
    private(set) var tree: TreeDiffTree
    private(set) var options: TreeDiffOptions
    @Published private(set) var rows: [TreeDiffRow] = []
    /// Bumped when the tree is rebuilt, so cached rows redraw.
    @Published private(set) var generation = 0

    @Published var searchText: String = "" {
        didSet { if searchText != oldValue { searchDidChange() } }
    }
    @Published var onlyChanges: Bool = false {
        didSet { if onlyChanges != oldValue { recomputeMatches(); refresh() } }
    }

    private(set) var expanded = Set<Int>()
    private(set) var holdingExpanded = true
    private var savedExpansion: Set<Int>?
    private(set) var queryWords: [String] = []
    private var selfMatch: [Bool] = []
    private var descMatch: [Bool] = []
    private var removedMatch: [Bool] = []
    /// How many removed items the current search / filter leaves visible.
    private(set) var visibleRemovedCount = 0

    var isSearching: Bool { !queryWords.isEmpty }
    var hasExpandableFolders: Bool { !tree.folderIndices.isEmpty || !tree.removed.isEmpty }

    init(changes: [TreeDiffChange], options: TreeDiffOptions) {
        self.tree = TreeDiffTree(changes: changes)
        self.options = options
        self.onlyChanges = options.showsOnlyChanges
        applyInitialExpansion()
        self.searchText = options.initialSearch
        if !options.initialSearch.isEmpty {
            searchDidChange()
        } else {
            recomputeMatches()
            refresh()
        }
    }

    func rebuild(changes: [TreeDiffChange]) {
        tree = TreeDiffTree(changes: changes)
        generation &+= 1
        savedExpansion = nil
        applyInitialExpansion()
        if isSearching {
            savedExpansion = expanded
            recomputeMatches()
            expanded = autoExpansionForSearch()
        } else {
            recomputeMatches()
        }
        refresh()
    }

    // MARK: Open / close

    func toggle(_ i: Int, recursive: Bool = false) {
        let opening = !expanded.contains(i)
        if recursive {
            var stack = [i]
            while let n = stack.popLast() {
                guard tree.nodes[n].isFolder else { continue }
                if opening { expanded.insert(n) } else { expanded.remove(n) }
                stack.append(contentsOf: tree.nodes[n].children)
            }
        } else if opening {
            expanded.insert(i)
        } else {
            expanded.remove(i)
        }
        refresh()
    }

    func toggleHolding() {
        holdingExpanded.toggle()
        refresh()
    }

    /// Makes sure the holding-folder group is listed and open (the red header chip uses
    /// it before scrolling there). A search that hides every removed item is cleared.
    func revealHolding() {
        if isSearching, visibleRemovedCount == 0 { searchText = "" }
        if !holdingExpanded {
            holdingExpanded = true
            refresh()
        }
    }

    /// The folded search words, for marking matches in the rows. Empty when not searching.
    var highlightWords: [String] { queryWords }

    func expandAll() {
        expanded = Set(tree.folderIndices)
        holdingExpanded = true
        refresh()
    }

    func collapseAll() {
        expanded.removeAll()
        holdingExpanded = false
        refresh()
    }

    private func applyInitialExpansion() {
        expanded.removeAll()
        holdingExpanded = true
        switch options.initialExpansion {
        case .collapsed:
            break
        case .all:
            expanded = Set(tree.folderIndices)
        case .depth(let d):
            for i in tree.folderIndices where tree.nodes[i].depth < d { expanded.insert(i) }
        case .paths(let paths):
            for raw in paths {
                var p = TreeDiffPaths.normalize(raw)
                while !p.isEmpty {
                    if let i = tree.index[p], tree.nodes[i].isFolder { expanded.insert(i) }
                    p = TreeDiffPaths.parent(p)
                }
            }
        }
    }

    // MARK: Search

    private func searchDidChange() {
        let words = TreeDiffPaths.searchFold(searchText)
            .split(separator: " ", omittingEmptySubsequences: true)
            .map(String.init)
        let wasSearching = isSearching
        queryWords = words
        if isSearching {
            if !wasSearching { savedExpansion = expanded }
            recomputeMatches()
            expanded = autoExpansionForSearch()
        } else {
            recomputeMatches()
            if let saved = savedExpansion { expanded = saved }
            savedExpansion = nil
        }
        refresh()
    }

    private func matches(_ key: String) -> Bool {
        for w in queryWords where !key.contains(w) { return false }
        return true
    }

    private func recomputeMatches() {
        let nodes = tree.nodes
        guard isSearching else {
            selfMatch = []
            descMatch = []
            removedMatch = []
            return
        }
        var selfM = [Bool](repeating: false, count: nodes.count)
        var descM = [Bool](repeating: false, count: nodes.count)
        for i in nodes.indices where matches(nodes[i].searchKey) { selfM[i] = true }
        // Children have higher indices than parents, so walking backwards fills ancestors.
        for i in nodes.indices.reversed() where selfM[i] || descM[i] {
            if onlyChanges, nodes[i].changeCount == 0 { continue }
            let p = nodes[i].parent
            if p >= 0 { descM[p] = true }
        }
        selfMatch = selfM
        descMatch = descM
        removedMatch = tree.removed.map { matches($0.searchKey) }
    }

    private func autoExpansionForSearch() -> Set<Int> {
        var s = Set<Int>()
        for i in descMatch.indices where descMatch[i] { s.insert(i) }
        if removedMatch.contains(true) { holdingExpanded = true }
        return s
    }

    // MARK: Rows

    func refresh() {
        var out: [TreeDiffRow] = []
        out.reserveCapacity(min(tree.nodes.count + tree.removed.count + 1, 8192))
        let nodes = tree.nodes
        let searching = isSearching
        let only = onlyChanges

        func visit(_ i: Int, revealed: Bool) {
            let n = nodes[i]
            if only, n.changeCount == 0 { return }
            let selfHit = searching && selfMatch[i]
            let descHit = searching && descMatch[i]
            if searching, !(revealed || selfHit || descHit) { return }
            let open = n.isFolder && expanded.contains(i)
            let context = (only && n.kind == .unchanged) || (searching && !selfHit && !revealed)
            out.append(TreeDiffRow(id: i, content: .node(i), depth: n.depth, isExpanded: open, isContext: context))
            guard open else { return }
            let childRevealed = revealed || (selfHit && !descHit)
            for c in n.children { visit(c, revealed: childRevealed) }
        }
        for r in tree.roots { visit(r, revealed: false) }

        var removedVisible: [Int] = []
        if searching {
            for j in tree.removed.indices where removedMatch[j] { removedVisible.append(j) }
        } else {
            removedVisible = Array(tree.removed.indices)
        }
        visibleRemovedCount = removedVisible.count
        if !removedVisible.isEmpty {
            out.append(TreeDiffRow(id: TreeDiffRow.holdingHeaderID, content: .holdingHeader, depth: 0,
                                   isExpanded: holdingExpanded, isContext: false))
            if holdingExpanded {
                for j in removedVisible {
                    out.append(TreeDiffRow(id: TreeDiffRow.removedID(j), content: .removed(j), depth: 1,
                                           isExpanded: false, isContext: false))
                }
            }
        }
        rows = out
    }
}
