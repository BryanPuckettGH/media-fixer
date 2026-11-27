import SwiftUI

/// A thumbnail this card is showing, for a particular file and cache generation.
private struct LoadedArtwork {
    let url: URL
    let generation: Int
    let image: CGImage
}

/// One poster: artwork (or generated placeholder), badges, hover lift, selection ring and either a
/// caption underneath (`.below`) or a title revealed on the artwork (`.onHover`).
///
/// Equatable on its inputs, so a selection change only re-renders the cards whose state changed.
struct PosterCard: View, Equatable {
    let item: PosterItem
    let isSelected: Bool
    let forceHover: Bool
    let captions: PosterCaptionStyle

    @State private var isHovering = false
    @State private var artwork: LoadedArtwork?
    @Environment(\.colorScheme) private var colorScheme

    nonisolated static func == (lhs: PosterCard, rhs: PosterCard) -> Bool {
        lhs.item == rhs.item && lhs.isSelected == rhs.isSelected
            && lhs.forceHover == rhs.forceHover && lhs.captions == rhs.captions
    }

    private var isLifted: Bool { isHovering || forceHover }
    /// Only the clean `.onHover` wall writes the title on the artwork; `.below` already shows it
    /// in the caption, and saying it twice is noise.
    private var revealsTitle: Bool { captions == .onHover && (isLifted || isSelected) }
    private var generation: Int { ThumbnailInvalidation.shared.generation }

    var body: some View {
        VStack(alignment: .leading, spacing: PosterMetrics.captionSpacing) {
            poster
            if captions == .below {
                caption
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityTitle)
        .accessibilityValue(item.badges.map(PosterText.spoken).joined(separator: ", "))
        .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : [.isButton])
        .help(PosterText.secondaryLine(for: item).map { "\(item.title)\n\($0)" } ?? item.title)
    }

    // MARK: Poster

    private var poster: some View {
        let shape = RoundedRectangle(cornerRadius: PosterMetrics.cornerRadius, style: .continuous)
        return Color.clear
            .aspectRatio(PosterMetrics.aspectRatio, contentMode: .fit)
            .overlay { artworkContent }
            .overlay(alignment: .bottom) { bottomOverlay }
            .overlay(alignment: .topLeading) { topBadges }
            .clipShape(shape)
            .overlay { shape.strokeBorder(edgeColor, lineWidth: 0.5) }
            .overlay {
                // Gentle rim light while lifted.
                shape.strokeBorder(
                    LinearGradient(
                        colors: [.white.opacity(isLifted ? 0.35 : 0), .white.opacity(0)],
                        startPoint: .top,
                        endPoint: .center
                    ),
                    lineWidth: 1
                )
            }
            .background {
                // The shadow is cast by a plain shape, not the composited poster: SwiftUI then
                // doesn't rasterise artwork + badges offscreen just to find the silhouette.
                shape
                    .fill(Color.black)
                    .shadow(color: .black.opacity(shadowOpacity), radius: isLifted ? 16 : 5, y: isLifted ? 10 : 3)
            }
            .overlay { selectionRing }
            .overlay(alignment: .topTrailing) { selectionCheck }
            .scaleEffect(isLifted ? PosterMetrics.hoverScale : 1)
            .offset(y: isLifted ? PosterMetrics.hoverLift : 0)
            .animation(.spring(response: 0.3, dampingFraction: 0.72), value: isLifted)
            .animation(.easeOut(duration: 0.16), value: isSelected)
            .onHover { isHovering = $0 }
            .task(id: TaskKey(url: item.posterFile, generation: generation)) { await loadArtwork() }
    }

    /// The real poster when there is one; otherwise the generated placeholder. A freshly decoded
    /// poster fades in over the placeholder, which leaves once the fade is done. Cards whose art is
    /// already cached never lay out a placeholder at all.
    private var artworkContent: some View {
        let image = currentImage
        return ZStack {
            if image == nil {
                PosterPlaceholder(title: item.title, kind: item.kind)
                    .transition(.asymmetric(
                        insertion: .identity,
                        removal: .opacity.animation(.linear(duration: 0.01).delay(0.3))
                    ))
            }
            if let image {
                Image(decorative: image, scale: 1)
                    .resizable()
                    .interpolation(.high)
                    .scaledToFill()
                    .transition(.opacity)
            }
        }
        .clipped()
    }

    /// Artwork to show right now: the image this card holds, else a cache hit
    /// (pure memory lookup, so scrolling back to a poster never flickers).
    private var currentImage: CGImage? {
        guard let url = item.posterFile else { return nil }
        if let artwork, artwork.url == url, artwork.generation == generation {
            return artwork.image
        }
        return ThumbnailLoader.shared.cachedImage(for: url)
    }

    private func loadArtwork() async {
        guard let url = item.posterFile else { return }
        let generation = self.generation
        if let artwork, artwork.url == url, artwork.generation == generation { return }
        if let cached = ThumbnailLoader.shared.cachedImage(for: url) {
            // Hold on to it: if the cache evicts it later, this card must not fall back to the
            // placeholder while it is on screen.
            artwork = LoadedArtwork(url: url, generation: generation, image: cached)
            return
        }
        guard let image = await ThumbnailLoader.shared.thumbnail(for: url), !Task.isCancelled else { return }
        withAnimation(.easeOut(duration: 0.28)) {
            artwork = LoadedArtwork(url: url, generation: generation, image: image)
        }
    }

    // MARK: Overlays

    private var pictureBadges: [PosterBadge] { item.badges.filter { !$0.tone.isOutcome } }
    private var outcomeBadges: [PosterBadge] { item.badges.filter { $0.tone.isOutcome } }

    @ViewBuilder
    private var topBadges: some View {
        if !pictureBadges.isEmpty {
            BadgeFlow(badges: pictureBadges)
                .padding(PosterMetrics.edgeInset)
                // Keep clear of the selection check in the top-right corner.
                .padding(.trailing, isSelected ? PosterMetrics.checkSize + 4 : 0)
        }
    }

    /// Outcome badges on a soft shade; in `.onHover` mode, the title panel when revealed.
    private var bottomOverlay: some View {
        ZStack(alignment: .bottomLeading) {
            if revealsTitle {
                titlePanel
                    .transition(.opacity.combined(with: .offset(y: 6)))
            } else if !outcomeBadges.isEmpty {
                BadgeFlow(badges: outcomeBadges)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(PosterMetrics.edgeInset)
                    .padding(.top, 24)
                    .background {
                        LinearGradient(colors: [.black.opacity(0), .black.opacity(0.55)], startPoint: .top, endPoint: .bottom)
                    }
                    .transition(.opacity)
            }
        }
        .animation(.easeOut(duration: 0.2), value: revealsTitle)
    }

    /// Title, year/subtitle and outcome badges on a near-opaque panel. Real posters print their own
    /// lettering at the bottom; the panel is dark enough that it never shows through the text.
    private var titlePanel: some View {
        VStack(alignment: .leading, spacing: 6) {
            if !outcomeBadges.isEmpty {
                BadgeFlow(badges: outcomeBadges)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(item.title)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(.white)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                if let line = PosterText.secondaryLine(for: item) {
                    Text(line)
                        .font(.system(size: 11))
                        .foregroundStyle(.white.opacity(0.72))
                        .lineLimit(2)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, PosterMetrics.edgeInset)
        .padding(.bottom, PosterMetrics.edgeInset + 2)
        .padding(.top, 40)
        .background {
            // Fixed 24-pt feather, then 16 pt of solid panel before the first line (whatever the text's height).
            VStack(spacing: 0) {
                LinearGradient(colors: [.black.opacity(0), .black.opacity(0.9)], startPoint: .top, endPoint: .bottom)
                    .frame(height: 24)
                LinearGradient(colors: [.black.opacity(0.9), .black.opacity(0.96)], startPoint: .top, endPoint: .bottom)
            }
        }
    }

    @ViewBuilder
    private var selectionRing: some View {
        if isSelected {
            let outset = PosterMetrics.ringGap + PosterMetrics.ringWidth
            RoundedRectangle(cornerRadius: PosterMetrics.cornerRadius + outset, style: .continuous)
                .strokeBorder(Color.accentColor, lineWidth: PosterMetrics.ringWidth)
                .padding(-outset)
                .transition(.opacity)
        }
    }

    @ViewBuilder
    private var selectionCheck: some View {
        if isSelected {
            Image(systemName: "checkmark")
                .font(.system(size: 9.5, weight: .heavy))
                .foregroundStyle(.white)
                .frame(width: PosterMetrics.checkSize, height: PosterMetrics.checkSize)
                .background(Circle().fill(Color.accentColor))
                .overlay(Circle().strokeBorder(.white, lineWidth: 1.5))
                .shadow(color: .black.opacity(0.3), radius: 2, y: 1)
                // Centred on the badge row (16-pt badges at an 8-pt inset).
                .padding(PosterMetrics.edgeInset + PosterMetrics.badgeHeight / 2 - PosterMetrics.checkSize / 2)
                .transition(.scale.combined(with: .opacity))
        }
    }

    // MARK: Caption

    private var caption: some View {
        // Titles get up to two lines: in a collection they share long prefixes ("Harry Potter and
        // the …"), so one line would make them indistinguishable. A hidden template reserves two
        // title lines plus the year line, so every row lines up while the year sits right under
        // the title. Longer titles end in "…"; the tooltip has the full title.
        ZStack(alignment: .topLeading) {
            captionLines(title: "X\nX", secondary: "X")
                .hidden()
                .accessibilityHidden(true)
            captionLines(title: item.title, secondary: PosterText.secondaryLine(for: item) ?? "")
        }
    }

    private func captionLines(title: String, secondary: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(isSelected ? Color.accentColor : Color.primary)
                .lineLimit(2)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
            if !secondary.isEmpty {
                Text(secondary)
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: Helpers

    private var edgeColor: Color {
        colorScheme == .dark ? .white.opacity(0.1) : .black.opacity(0.08)
    }

    private var shadowOpacity: Double {
        switch (colorScheme == .dark, isLifted) {
        case (true, true): return 0.62
        case (true, false): return 0.4
        case (false, true): return 0.24
        case (false, false): return 0.15
        }
    }

    private var accessibilityTitle: String {
        [item.title, item.year.map(String.init), item.subtitle].compactMap { $0 }.joined(separator: ", ")
    }

    private struct TaskKey: Equatable {
        let url: URL?
        let generation: Int
    }
}
