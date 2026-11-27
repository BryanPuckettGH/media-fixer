import SwiftUI

/// One badge: a 16-pt tag with optional symbol. Picture/sound tones are dark glass; outcome tones
/// are solid colour with a status glyph.
struct BadgePill: View {
    let badge: PosterBadge

    var body: some View {
        let tone = badge.tone
        let shape = RoundedRectangle(cornerRadius: 4, style: .continuous)
        HStack(spacing: 3) {
            if let symbol = badge.systemImage ?? tone.defaultSymbol {
                Image(systemName: symbol)
                    .font(.system(size: 7.5, weight: .black))
            }
            Text(badge.text)
                .font(.system(size: 9.5, weight: .bold, design: .rounded))
                .tracking(0.4)
                .lineLimit(1)
                .fixedSize()
        }
        .foregroundStyle(tone.foreground)
        .padding(.horizontal, 5)
        .frame(height: PosterMetrics.badgeHeight)
        .background { shape.fill(tone.fill) }
        .overlay { shape.strokeBorder(tone.stroke, lineWidth: 0.5) }
    }
}

/// A row of badges that wraps onto a new line when the poster is narrow.
struct BadgeFlow: View {
    let badges: [PosterBadge]

    var body: some View {
        FlowLayout(spacing: 4, lineSpacing: 4) {
            ForEach(Array(badges.enumerated()), id: \.offset) { _, badge in
                BadgePill(badge: badge)
            }
        }
    }
}

/// Minimal wrapping layout (leading-aligned rows).
struct FlowLayout: Layout {
    var spacing: CGFloat
    var lineSpacing: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout [CGSize]) -> CGSize {
        let rows = arrange(maxWidth: proposal.width ?? .infinity, sizes: cache)
        let width = rows.map(\.width).max() ?? 0
        let height = rows.map(\.height).reduce(0, +) + lineSpacing * CGFloat(max(0, rows.count - 1))
        return CGSize(width: width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout [CGSize]) {
        var y = bounds.minY
        for row in arrange(maxWidth: bounds.width, sizes: cache) {
            var x = bounds.minX
            for index in row.indices {
                let size = cache[index]
                subviews[index].place(at: CGPoint(x: x, y: y + (row.height - size.height) / 2), proposal: .unspecified)
                x += size.width + spacing
            }
            y += row.height + lineSpacing
        }
    }

    /// Each badge is measured once per layout pass, not once per row attempt.
    func makeCache(subviews: Subviews) -> [CGSize] {
        subviews.map { $0.sizeThatFits(.unspecified) }
    }

    func updateCache(_ cache: inout [CGSize], subviews: Subviews) {
        cache = makeCache(subviews: subviews)
    }

    private struct Row {
        var indices: [Int] = []
        var width: CGFloat = 0
        var height: CGFloat = 0
    }

    private func arrange(maxWidth: CGFloat, sizes: [CGSize]) -> [Row] {
        var rows: [Row] = []
        var current = Row()
        for (index, size) in sizes.enumerated() {
            let needed = current.indices.isEmpty ? size.width : current.width + spacing + size.width
            if needed > maxWidth, !current.indices.isEmpty {
                rows.append(current)
                current = Row()
            }
            current.width = current.indices.isEmpty ? size.width : current.width + spacing + size.width
            current.height = max(current.height, size.height)
            current.indices.append(index)
        }
        if !current.indices.isEmpty { rows.append(current) }
        return rows
    }
}
