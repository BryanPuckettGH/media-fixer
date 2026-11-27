import Foundation

/// One planned change to a file or folder, as shown by ``TreeDiffView``.
///
/// Paths are relative to the library folder and use `/` between names, for example
/// `"Harry Potter/Harry Potter and the Sorcerer's Stone (2001)/poster.jpg"`.
///
/// ```swift
/// TreeDiffChange(id: "op-12",
///                before: "Inception.2010.1080p.BluRay.x264-[YTS.AM]/Inception.2010.1080p.BluRay.x264-[YTS.AM].mp4",
///                after: "Inception (2010)/Inception (2010) [1080p].mp4",
///                kind: .rename)
/// ```
///
/// You don't need to list every folder: folders on the way to an `after` path are added
/// automatically. A folder that did not exist before is shown as new, or, when all of its
/// files came out of one old folder that disappears, as that old folder renamed or moved
/// ("was: Inception.2010.1080p.BluRay.x264-[YTS.AM]"). Whether a file reads as *renamed* or
/// *moved* is worked out from the two paths, so a file that simply travels with its renamed
/// folder is shown as renamed (or unchanged), not moved.
public struct TreeDiffChange: Identifiable, Hashable, Sendable {

    /// What happens to the item.
    public enum Kind: String, CaseIterable, Hashable, Sendable {
        /// Same folder, new name.
        case rename
        /// A different folder (and possibly a new name too).
        case move
        /// Leaves the library and goes to the holding folder. Nothing is deleted.
        case remove
        /// A brand-new item, usually a folder such as a collection folder.
        case create
        /// Stays exactly where it is.
        case unchanged
    }

    /// Any stable, unique identifier (for example the engine's operation id).
    public var id: String
    /// Path before tidying, relative to the library folder. Empty for new items.
    public var before: String
    /// Path after tidying, relative to the library folder. Empty for removed items.
    public var after: String
    /// What happens to the item.
    public var kind: Kind
    /// Optional plain-English reason, shown in small text (for example "Lower-quality copy").
    public var note: String?
    /// `true` for folders, `false` for files, `nil` to work it out from the name and the
    /// other paths (anything that contains other items is a folder).
    public var isFolder: Bool?

    public init(id: String,
                before: String,
                after: String,
                kind: Kind,
                note: String? = nil,
                isFolder: Bool? = nil) {
        self.id = id
        self.before = before
        self.after = after
        self.kind = kind
        self.note = note
        self.isFolder = isFolder
    }
}

/// Display options for ``TreeDiffView``. Every value has a sensible default.
public struct TreeDiffOptions: Hashable, Sendable {

    /// What kind of library is shown. Only changes the wording of counts
    /// ("Harry Potter — 8 movies" or "Season 01 — 10 episodes").
    public enum Library: String, Hashable, Sendable {
        case movies
        case tvShows
    }

    /// Which folders start open.
    public enum Expansion: Hashable, Sendable {
        /// Only the top level is visible.
        case collapsed
        /// Folders up to this depth start open (1 opens the top-level folders).
        case depth(Int)
        /// Every folder starts open.
        case all
        /// These folders (paths *after* tidying) and the folders that hold them start open.
        case paths(Set<String>)
    }

    /// Large title above the tree.
    public var title: String
    /// Movies or TV shows (wording of the counts).
    public var library: Library
    /// Which folders start open.
    public var initialExpansion: Expansion
    /// Starting value of the "Only show changes" switch.
    public var showsOnlyChanges: Bool
    /// Starting search text (normally empty).
    public var initialSearch: String
    /// Shows the title, the summary chips and the search / filter / expand controls.
    public var showsHeader: Bool
    /// Title of the group that lists removed items.
    public var holdingFolderTitle: String
    /// Reassuring line under that title.
    public var holdingFolderSubtitle: String

    public init(title: String = "After tidying",
                library: Library = .movies,
                initialExpansion: Expansion = .collapsed,
                showsOnlyChanges: Bool = false,
                initialSearch: String = "",
                showsHeader: Bool = true,
                holdingFolderTitle: String = "Going to the holding folder",
                holdingFolderSubtitle: String = "Nothing is deleted. Undo puts everything back.") {
        self.title = title
        self.library = library
        self.initialExpansion = initialExpansion
        self.showsOnlyChanges = showsOnlyChanges
        self.initialSearch = initialSearch
        self.showsHeader = showsHeader
        self.holdingFolderTitle = holdingFolderTitle
        self.holdingFolderSubtitle = holdingFolderSubtitle
    }
}
