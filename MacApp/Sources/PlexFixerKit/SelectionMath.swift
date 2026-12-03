import Foundation

/// Small pure helpers behind keyboard selection and the file menu, kept here so they can be tested.
public enum SelectionMath {
    /// The id `delta` places after `current` in `order`, clamped to the ends.
    /// With no current id (or one that is no longer shown), moving down starts at the top and up at the bottom.
    public static func step<ID: Equatable>(_ order: [ID], from current: ID?, by delta: Int) -> ID? {
        guard !order.isEmpty else { return nil }
        guard let current, let i = order.firstIndex(of: current) else {
            return delta >= 0 ? order.first : order.last
        }
        let j = min(max(i + delta, 0), order.count - 1)
        return order[j]
    }

    /// The selected ids that are still on screen. `visible == nil` means "no filter" (every id counts).
    /// Used so that "Move to Trash…" never includes rows that a search has hidden.
    public static func onlyVisible<ID: Hashable>(_ ids: Set<ID>, visible: Set<ID>?) -> Set<ID> {
        guard let visible else { return ids }
        return ids.intersection(visible)
    }
}
