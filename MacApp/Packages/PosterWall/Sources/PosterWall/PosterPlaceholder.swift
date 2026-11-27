import SwiftUI

/// Generated artwork for a title without a usable poster: a cinematic gradient picked from a
/// stable hash of the title, big serif initials, a film (or TV) icon and the title in small caps.
/// The same title always gets the same colours.
struct PosterPlaceholder: View {
    let title: String
    let kind: PosterItem.Kind

    var body: some View {
        let palette = PosterPalette.forTitle(title)
        GeometryReader { geometry in
            let width = geometry.size.width
            let height = geometry.size.height
            ZStack {
                LinearGradient(colors: [palette.top, palette.bottom], startPoint: .topLeading, endPoint: .bottomTrailing)

                // Soft spotlight from the top, like light falling on a theatre curtain.
                RadialGradient(
                    colors: [palette.glow.opacity(0.5), palette.glow.opacity(0)],
                    center: UnitPoint(x: 0.28, y: -0.05),
                    startRadius: 0,
                    endRadius: width * 1.15
                )

                // Diagonal sheen.
                LinearGradient(
                    stops: [
                        .init(color: .white.opacity(0), location: 0.30),
                        .init(color: .white.opacity(0.07), location: 0.47),
                        .init(color: .white.opacity(0), location: 0.62),
                    ],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )

                // Vignette for depth at the bottom.
                LinearGradient(colors: [.black.opacity(0), .black.opacity(0.35)], startPoint: .center, endPoint: .bottom)

                // Fine inner frame, like a printed one-sheet.
                RoundedRectangle(cornerRadius: max(2, width * 0.02), style: .continuous)
                    .strokeBorder(.white.opacity(0.13), lineWidth: 1)
                    .padding(width * 0.055)

                let initials = PosterText.initials(for: title)
                VStack(spacing: width * 0.045) {
                    Image(systemName: kind == .show ? "tv" : "film")
                        .font(.system(size: width * 0.085, weight: .medium))
                        .foregroundStyle(.white.opacity(0.55))

                    Text(initials)
                        .font(.system(size: width * 0.31, weight: .bold, design: .serif))
                        .foregroundStyle(.white.opacity(0.96))
                        .lineLimit(1)
                        .minimumScaleFactor(0.4)
                        .shadow(color: .black.opacity(0.28), radius: width * 0.04, y: width * 0.02)
                        .padding(.horizontal, width * 0.1)

                    Capsule()
                        .fill(.white.opacity(0.45))
                        .frame(width: width * 0.16, height: 1.5)

                    // "1917" already shows the whole title as its initials.
                    Text(initials == title.uppercased() ? " " : title.uppercased())
                        .font(.system(size: max(7.5, width * 0.06), weight: .semibold))
                        .tracking(width * 0.006)
                        .multilineTextAlignment(.center)
                        .lineLimit(3)
                        .minimumScaleFactor(0.8)
                        .foregroundStyle(.white.opacity(0.82))
                        .padding(.horizontal, width * 0.12)
                }
                .frame(width: width)
                .offset(y: -height * 0.015)
            }
            .frame(width: width, height: height)
        }
        .accessibilityHidden(true)
    }
}
