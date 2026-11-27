import SwiftUI

// Small internal building blocks. Everything is drawn with plain SwiftUI shapes and text
// (no AppKit-backed controls), so it looks the same in the app and in ImageRenderer previews.
//
// Type scale (macOS points): card title 22 bold, resolution pill 18 bold rounded, body 13,
// values 12 semibold, labels 11 secondary, fine print 10. Spacing comes from `DCSpace`.

// MARK: - Resolution pill and HDR badge

/// The "4K" / "1080p" pill. The copy with the sharpest picture gets the solid, inverted style,
/// but only when another copy is smaller (a tie singles nobody out).
struct ResolutionPill: View {
    let label: String
    let emphasized: Bool

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let palette = DCPalette(scheme)
        Text(label)
            .font(.system(size: 18, weight: .bold, design: .rounded))
            .monospacedDigit()
            .lineLimit(1)
            .foregroundStyle(emphasized ? palette.inverseText : Color.primary)
            .padding(.horizontal, 10)
            .padding(.vertical, 3)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(emphasized ? Color.primary : Color.primary.opacity(scheme == .dark ? 0.12 : 0.07))
            )
            .fixedSize()
    }
}

/// Outlined "HDR10" / "DOLBY VISION" badge, in the style of the Apple TV app.
struct HDRBadge: View {
    let text: String

    var body: some View {
        Text(text.uppercased())
            .font(.system(size: 10, weight: .bold))
            .tracking(0.5)
            .lineLimit(1)
            .foregroundStyle(Color.primary.opacity(0.78))
            .padding(.horizontal, 6)
            .padding(.vertical, 3)
            .overlay(
                RoundedRectangle(cornerRadius: 4, style: .continuous)
                    .strokeBorder(Color.primary.opacity(0.42), lineWidth: 1)
            )
            .fixedSize()
    }
}

// MARK: - Decision chip

/// Solid KEEP / REMOVE / CHECK chip.
struct DecisionChip: View {
    let decision: DuplicateCopy.Decision

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        HStack(spacing: DCSpace.xs) {
            Image(systemName: decision.symbolName)
                .font(.system(size: 10, weight: .bold))
            Text(decision.chipTitle)
                .font(.system(size: 11, weight: .bold, design: .rounded))
                .tracking(0.6)
        }
        .foregroundStyle(DCPalette(scheme).inverseText)
        .padding(.horizontal, DCSpace.s)
        .padding(.vertical, DCSpace.xs)
        .background(Capsule().fill(decision.ink(scheme)))
        .fixedSize()
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(decision.spokenName))
    }
}

/// Orange "Needs a look" capsule for groups that contain a `.check` copy.
struct NeedsLookBadge: View {
    var compact = false

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let check = DuplicateCopy.Decision.check
        HStack(spacing: DCSpace.xs) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: compact ? 9 : 10, weight: .bold))
            Text("Needs a look")
                .font(.system(size: compact ? 10 : 11, weight: .semibold))
        }
        .foregroundStyle(check.ink(scheme))
        .padding(.horizontal, compact ? 6 : DCSpace.s)
        .padding(.vertical, compact ? 1 : 3)
        .background(Capsule().fill(check.tint(scheme).opacity(scheme == .dark ? 0.18 : 0.12)))
        .fixedSize()
    }
}

// MARK: - Comparison bar

/// "Bitrate ▓▓▓▓▓░░░ 48.6 Mb/s": a label, the value and a bar scaled to the best copy.
struct MetricBar: View {
    let label: String
    let value: String
    /// 0...1 of the best copy; `nil` when unknown (empty track).
    let fraction: Double?
    let fill: Color
    let track: Color

    var body: some View {
        VStack(alignment: .leading, spacing: DCSpace.xs) {
            HStack(alignment: .firstTextBaseline, spacing: DCSpace.xs) {
                Text(label)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                Spacer(minLength: DCSpace.xs)
                Text(value)
                    .font(.callout.weight(.semibold))
                    .monospacedDigit()
                    .foregroundStyle(fraction == nil ? .secondary : .primary)
                    .lineLimit(1)
            }
            BarTrack(fraction: fraction, fill: fill, track: track)
                .frame(height: 6)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(label))
        .accessibilityValue(Text(value))
    }
}

struct BarTrack: View {
    let fraction: Double?
    let fill: Color
    let track: Color

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(track)
                if let fraction {
                    Capsule()
                        .fill(LinearGradient(colors: [fill.opacity(0.78), fill], startPoint: .leading, endPoint: .trailing))
                        .frame(width: max(geo.size.height, geo.size.width * fraction))
                }
            }
        }
    }
}

// MARK: - Facts

/// "Running time ........ 2h 41m": a secondary label with a value on the right.
/// Every row has the same minimum height, so a "+50 min" badge cannot push later rows down
/// and break the alignment across side-by-side tiles.
struct FactRow<Value: View>: View {
    let label: String
    var spread = true
    @ViewBuilder let value: Value

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: DCSpace.s) {
            Text(label)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .lineLimit(1)
            if spread { Spacer(minLength: DCSpace.s) }
            value
                .font(.callout)
        }
        .frame(minHeight: 18)
    }
}

// MARK: - Path

/// File name on top, folder underneath, both truncated in the middle; full path in the tooltip.
struct PathLabel: View {
    let path: String
    let onReveal: ((String) -> Void)?

    var body: some View {
        let name = (path as NSString).lastPathComponent
        let folder = ((path as NSString).deletingLastPathComponent as NSString).abbreviatingWithTildeInPath
        HStack(alignment: .center, spacing: DCSpace.s) {
            Image(systemName: "film")
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(.secondary)
                .frame(width: 16)
            VStack(alignment: .leading, spacing: DCSpace.xxs) {
                Text(name.isEmpty ? path : name)
                    .font(.subheadline.weight(.medium))
                    .lineLimit(1)
                    .truncationMode(.middle)
                if !folder.isEmpty {
                    Text(folder)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .help(path)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text("File"))
            .accessibilityValue(Text(path))

            if let onReveal {
                Button {
                    onReveal(path)
                } label: {
                    Image(systemName: "magnifyingglass")
                }
                .buttonStyle(RoundIconButtonStyle())
                .help("Show in Finder")
                .accessibilityLabel(Text("Show in Finder"))
            }
        }
    }
}

/// Small round icon button drawn without AppKit; brightens on hover.
struct RoundIconButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        RoundIconButton(configuration: configuration)
    }
}

private struct RoundIconButton: View {
    let configuration: ButtonStyleConfiguration
    @State private var hovering = false

    var body: some View {
        configuration.label
            .font(.system(size: 11, weight: .bold))
            .foregroundStyle(hovering ? .primary : .secondary)
            .frame(width: 24, height: 24)
            .background(
                Circle().fill(Color.primary.opacity(configuration.isPressed ? 0.20 : hovering ? 0.12 : 0.07))
            )
            .contentShape(Circle())
            .onHover { hovering = $0 }
    }
}

// MARK: - Controls

/// A macOS-style switch drawn in SwiftUI (the system switch is AppKit-backed and does not
/// show up in ImageRenderer). Keeps Toggle semantics for accessibility and keyboard use.
struct DCSwitchStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        SwitchRow(configuration: configuration)
    }
}

private struct SwitchRow: View {
    let configuration: ToggleStyleConfiguration

    @Environment(\.colorScheme) private var scheme
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        Button {
            configuration.isOn.toggle()
        } label: {
            HStack(alignment: .center, spacing: DCSpace.m) {
                configuration.label
                    .frame(maxWidth: .infinity, alignment: .leading)
                SwitchKnob(isOn: configuration.isOn, scheme: scheme)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .opacity(isEnabled ? 1 : 0.5)
        // VoiceOver sees a real switch, not a button.
        .accessibilityRepresentation {
            Toggle(isOn: configuration.$isOn) { configuration.label }
                .toggleStyle(.switch)
        }
    }
}

private struct SwitchKnob: View {
    let isOn: Bool
    let scheme: ColorScheme

    var body: some View {
        ZStack(alignment: isOn ? .trailing : .leading) {
            Capsule()
                .fill(isOn ? Color.accentColor : Color.primary.opacity(scheme == .dark ? 0.22 : 0.14))
            Circle()
                .fill(Color.white)
                .shadow(color: .black.opacity(0.22), radius: 1, x: 0, y: 0.5)
                .padding(2)
        }
        .frame(width: 36, height: 20)
        .animation(.snappy(duration: 0.18), value: isOn)
    }
}

/// Three-state checkbox (off / some / all) used by the compact row.
struct GroupCheckbox: View {
    enum State { case off, mixed, on }

    let state: State
    let action: () -> Void

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        Button(action: action) {
            ZStack {
                RoundedRectangle(cornerRadius: 4, style: .continuous)
                    .fill(state == .off ? Color.clear : Color.accentColor)
                RoundedRectangle(cornerRadius: 4, style: .continuous)
                    .strokeBorder(state == .off ? Color.primary.opacity(scheme == .dark ? 0.35 : 0.28) : Color.clear, lineWidth: 1.2)
                if state != .off {
                    Image(systemName: state == .on ? "checkmark" : "minus")
                        .font(.system(size: 9, weight: .heavy))
                        .foregroundStyle(Color.white)
                }
            }
            .frame(width: 16, height: 16)
            .padding(DCSpace.xs)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(.isToggle)
        .accessibilityValue(Text(state == .on ? "On" : state == .mixed ? "Some copies" : "Off"))
    }
}

// MARK: - Poster

/// The poster when the app has one, otherwise a calm gradient with the title's initials.
///
/// The view takes exactly the size it is offered: a poster of any shape (even a wide episode
/// still) fills that frame and is clipped to it, instead of spilling over its neighbours.
struct PosterThumb: View {
    let title: String
    let poster: Image?
    var cornerRadius: CGFloat = 8

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        Color.clear
            .overlay {
                if let poster {
                    poster
                        .resizable()
                        .interpolation(.high)
                        .scaledToFill()
                } else {
                    ZStack {
                        LinearGradient(colors: Self.colors(for: title), startPoint: .topLeading, endPoint: .bottomTrailing)
                        GeometryReader { geo in
                            Text(Self.monogram(for: title))
                                .font(.system(size: max(9, geo.size.width * 0.36), weight: .bold, design: .rounded))
                                .foregroundStyle(Color.white.opacity(0.94))
                                .shadow(color: .black.opacity(0.25), radius: 1, x: 0, y: 1)
                                .frame(width: geo.size.width, height: geo.size.height)
                        }
                    }
                }
            }
            .clipShape(shape)
            .overlay(shape.strokeBorder(Color.white.opacity(0.14), lineWidth: 0.5))
            .shadow(color: .black.opacity(0.18), radius: 3, x: 0, y: 2)
            .accessibilityHidden(true)
    }

    /// Stable colours per title (FNV-1a hash; `hashValue` changes between launches).
    static func colors(for title: String) -> [Color] {
        var hash: UInt32 = 2_166_136_261
        for scalar in title.unicodeScalars {
            hash = (hash ^ scalar.value) &* 16_777_619
        }
        let hue = Double(hash % 360) / 360
        let second = (hue + 0.07).truncatingRemainder(dividingBy: 1)
        return [
            Color(hue: hue, saturation: 0.48, brightness: 0.80),
            Color(hue: second, saturation: 0.70, brightness: 0.42),
        ]
    }

    /// "Harry Potter and the Chamber of Secrets" -> "HP"; "Inception" -> "I";
    /// "The Office · S02E04 · The Fire" -> "O" (the initials stop at a subtitle separator).
    static func monogram(for title: String) -> String {
        let skip: Set<String> = ["the", "a", "an", "and", "of", "le", "la", "les"]
        var head = Substring(title)
        for separator in [":", "\u{00B7}", " - ", " \u{2013} ", " \u{2014} ", "("] {
            if let range = head.range(of: separator), range.lowerBound > head.startIndex {
                head = head[..<range.lowerBound]
            }
        }
        let words = head
            .split(whereSeparator: { !$0.isLetter && !$0.isNumber })
            .map(String.init)
            .filter { !skip.contains($0.lowercased()) }
        let letters = words.prefix(2).compactMap { $0.first.map { String($0).uppercased() } }.joined()
        return letters.isEmpty ? "?" : letters
    }
}
