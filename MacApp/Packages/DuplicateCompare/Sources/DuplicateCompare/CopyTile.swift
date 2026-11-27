import SwiftUI

/// One copy inside ``DuplicateCompareCard``: a column when there is room, a full-width row when not.
struct CopyTile: View {
    enum Arrangement { case column, row }

    let copy: DuplicateCopy
    let metrics: GroupMetrics
    let arrangement: Arrangement
    /// Every reason in the group. In columns the reason box is sized to the longest one, so the
    /// bars below line up across copies.
    let reasonSizers: [String]
    @Binding var isIncluded: Bool
    let onReveal: ((String) -> Void)?

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let palette = DCPalette(scheme)
        let tint = copy.decision.tint(scheme)
        // Spacing 0 on the outer stack: a Spacer inside a spaced stack would add the gap twice.
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: DCSpace.l) {
                hero
                verdict(tint: tint)
                bars(palette: palette)
                facts
                PathLabel(path: copy.path, onReveal: onReveal)
            }
            if arrangement == .column {
                // Pushes the footer to the bottom so the switches line up across columns.
                Spacer(minLength: 0)
            }
            footer(palette: palette)
                .padding(.top, DCSpace.l)
        }
        .padding(DCSpace.l)
        .frame(maxWidth: .infinity, maxHeight: arrangement == .column ? .infinity : nil, alignment: .topLeading)
        .background(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .fill(palette.tile)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .strokeBorder(borderColor(tint: tint, palette: palette), lineWidth: copy.decision == .remove ? 1 : 1.5)
        )
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Text("\(copy.displayResolution) copy. \(copy.decision.spokenName)."))
    }

    // MARK: Sections

    private var hero: some View {
        HStack(alignment: .center, spacing: DCSpace.s) {
            ResolutionPill(label: copy.displayResolution, emphasized: metrics.isBestPicture(copy))
            if let hdr = copy.hdr?.trimmingCharacters(in: .whitespaces), !hdr.isEmpty {
                HDRBadge(text: hdr)
            }
            Spacer(minLength: 0)
            if arrangement == .row {
                DecisionChip(decision: copy.decision)
            }
        }
    }

    private func verdict(tint: Color) -> some View {
        VStack(alignment: .leading, spacing: DCSpace.s) {
            if arrangement == .column {
                DecisionChip(decision: copy.decision)
            }
            reason
        }
        .padding(DCSpace.m)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(tint.opacity(scheme == .dark ? 0.13 : 0.08))
        )
    }

    @ViewBuilder private var reason: some View {
        if arrangement == .column && reasonSizers.count > 1 {
            // Hidden copies of every reason make this box as tall as the longest one. The
            // sizers never change order within a render, so their offsets are stable ids.
            ZStack(alignment: .topLeading) {
                ForEach(Array(reasonSizers.enumerated()), id: \.offset) { item in
                    reasonText(item.element)
                        .hidden()
                        .accessibilityHidden(true)
                }
                reasonText(copy.reason)
            }
            .frame(maxWidth: .infinity, alignment: .topLeading)
        } else {
            reasonText(copy.reason)
        }
    }

    private func reasonText(_ text: String) -> some View {
        Text(text)
            .font(.body)
            .foregroundStyle(.primary)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func bars(palette: DCPalette) -> some View {
        let picture = MetricBar(
            label: "Picture",
            value: DCFormat.dimensions(width: copy.width, height: copy.height),
            fraction: metrics.pictureFraction(copy),
            fill: palette.bar, track: palette.track)
        let bitrate = MetricBar(
            label: "Bitrate",
            value: copy.bitrateMbps.map { DCFormat.bitrate($0) } ?? "Unknown",
            fraction: metrics.bitrateFraction(copy),
            fill: palette.bar, track: palette.track)
        let size = MetricBar(
            label: "Size",
            value: DCFormat.bytes(copy.sizeBytes),
            fraction: metrics.sizeFraction(copy),
            fill: palette.bar, track: palette.track)
        if arrangement == .column {
            VStack(alignment: .leading, spacing: DCSpace.m) { picture; bitrate; size }
        } else {
            // Three bars side by side, or stacked when the card is very narrow.
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .top, spacing: DCSpace.l) { picture; bitrate; size }
                VStack(alignment: .leading, spacing: DCSpace.m) { picture; bitrate; size }
            }
        }
    }

    @ViewBuilder private var facts: some View {
        if arrangement == .column {
            VStack(alignment: .leading, spacing: DCSpace.xs) {
                FactRow(label: "Running time") { durationValue }
                FactRow(label: "Codec") { codecValue }
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: DCSpace.l) {
                FactRow(label: "Running time", spread: false) { durationValue }
                FactRow(label: "Codec", spread: false) { codecValue }
                Spacer(minLength: 0)
            }
        }
    }

    private var durationValue: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            if let delta = metrics.durationDelta(copy) {
                let big = abs(delta) >= 300
                let check = DuplicateCopy.Decision.check
                Text(DCFormat.durationDelta(delta))
                    .font(.caption.weight(.bold))
                    .monospacedDigit()
                    .foregroundStyle(big ? check.ink(scheme) : Color.secondary)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 1)
                    .background(Capsule().fill((big ? check.tint(scheme) : Color.secondary).opacity(scheme == .dark ? 0.18 : 0.12)))
                    .help("Runs \(DCFormat.durationDelta(delta).dropFirst()) \(delta >= 0 ? "longer" : "shorter") than the kept copy")
            }
            Text(copy.durationSeconds.map(DCFormat.duration) ?? "Unknown")
                .fontWeight(.semibold)
                .monospacedDigit()
                .foregroundStyle(copy.durationSeconds == nil ? .secondary : .primary)
        }
    }

    private var codecValue: some View {
        Text(copy.codec ?? "Unknown")
            .fontWeight(.semibold)
            .foregroundStyle(copy.codec == nil ? .secondary : .primary)
            .lineLimit(1)
    }

    @ViewBuilder private func footer(palette: DCPalette) -> some View {
        VStack(alignment: .leading, spacing: DCSpace.m) {
            Rectangle()
                .fill(palette.hairline)
                .frame(height: 1)
            if copy.decision == .keep {
                HStack(alignment: .center, spacing: DCSpace.m) {
                    VStack(alignment: .leading, spacing: DCSpace.xxs) {
                        Text("Stays in your library")
                            .font(.body.weight(.medium))
                        Text("The best copy you have")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    Image(systemName: "checkmark.circle.fill")
                        .font(.system(size: 18, weight: .semibold))
                        .foregroundStyle(DuplicateCopy.Decision.keep.ink(scheme))
                        .accessibilityHidden(true)
                }
            } else {
                Toggle(isOn: $isIncluded) {
                    VStack(alignment: .leading, spacing: DCSpace.xxs) {
                        Text("Move to holding folder")
                            .font(.body.weight(.medium))
                        Text(isIncluded ? "Frees \(DCFormat.bytes(copy.sizeBytes))" : "Stays in your library for now")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                }
                .toggleStyle(DCSwitchStyle())
                .help(isIncluded
                      ? "This copy will be moved to the Plex Fixer holding folder. You can undo it."
                      : "Turn on to move this copy to the Plex Fixer holding folder.")
            }
        }
    }

    private func borderColor(tint: Color, palette: DCPalette) -> Color {
        switch copy.decision {
        case .keep, .check: return tint.opacity(scheme == .dark ? 0.62 : 0.52)
        case .remove: return palette.stroke
        }
    }
}
