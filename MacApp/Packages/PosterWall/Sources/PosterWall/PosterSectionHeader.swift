import SwiftUI

/// Header above a section of posters: optional symbol tile, bold title, a count capsule and an
/// optional subtitle. Sizes follow the macOS type ramp (Title 22, Body 13, Subheadline 11).
struct PosterSectionHeader: View {
    let section: PosterSection
    let isFirst: Bool

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            if let symbol = section.systemImage {
                let tile = RoundedRectangle(cornerRadius: 8, style: .continuous)
                Image(systemName: symbol)
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(Color.accentColor)
                    .frame(width: 32, height: 32)
                    .background { tile.fill(Color.accentColor.opacity(0.14)) }
                    .overlay { tile.strokeBorder(Color.accentColor.opacity(0.22), lineWidth: 0.5) }
            }
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(section.title ?? "")
                        .font(.system(size: 22, weight: .bold))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Text("\(section.items.count)")
                        .font(.system(size: 11, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(.quaternary))
                        .alignmentGuide(.firstTextBaseline) { $0[.firstTextBaseline] + 1 }
                }
                if let subtitle = section.subtitle {
                    Text(subtitle)
                        .font(.system(size: 13))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            Spacer(minLength: 0)
        }
        // A section break reads as 48 pt (24 here + the grid's 24-pt row gap); the header sits
        // 24 pt above its own posters, so it clearly belongs to them.
        .padding(.top, isFirst ? 0 : 24)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(accessibilityText)
        .accessibilityAddTraits(.isHeader)
    }

    private var accessibilityText: String {
        let count = section.items.count == 1 ? "1 item" : "\(section.items.count) items"
        return [section.title, section.subtitle, count].compactMap { $0 }.joined(separator: ", ")
    }
}
