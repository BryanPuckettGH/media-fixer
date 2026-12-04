import AppKit
import PlexFixerKit
import SwiftUI

// Small shared pieces of UI.

/// KEEP / REMOVE / CHECK badges.
struct ActionBadge: View {
    let action: String

    var body: some View {
        Text(label)
            .font(.caption2.weight(.heavy))
            .tracking(0.6)
            .lineLimit(1)
            .fixedSize()
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .foregroundStyle(.white)
            .background(color.gradient, in: Capsule())
            .accessibilityLabel(label.capitalized)
    }

    var label: String {
        switch action {
        case "keep": return String(localized: "KEEP")
        case "remove": return String(localized: "REMOVE")
        default: return String(localized: "CHECK")
        }
    }

    var color: Color {
        switch action {
        case "keep": return .green
        case "remove": return .red
        default: return .orange
        }
    }
}

/// A coloured pill with text ("4K HDR", "1080p", "needs a look").
struct Pill: View {
    let text: String
    var color: Color = .secondary
    var filled = false

    var body: some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .foregroundStyle(filled ? Color.white : color)
            .background(filled ? AnyShapeStyle(color.gradient) : AnyShapeStyle(color.opacity(0.13)), in: Capsule())
            .lineLimit(1)
    }
}

extension QualityClass {
    var color: Color {
        switch self {
        case .uhdHDR: return .purple
        case .uhd: return .indigo
        case .fhd: return .blue
        case .hd: return .teal
        case .sd: return .orange
        case .unknown: return .gray
        }
    }
}

/// Tints a resolution label like "4K" or "720p (from the name)".
func resolutionColor(_ label: String) -> Color {
    let l = label.lowercased()
    if l.contains("4k") || l.contains("2160") { return .indigo }
    if l.contains("1080") { return .blue }
    if l.contains("720") { return .teal }
    if l.contains("unknown") || l.contains("read") { return .gray }
    return .orange
}

/// The summary cards on the Overview.
struct StatCard: View {
    let title: String
    let value: String
    var detail: String? = nil
    let symbol: String
    var tint: Color = .accentColor
    var action: (() -> Void)? = nil
    @State private var hovering = false

    var body: some View {
        Button { action?() } label: {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Image(systemName: symbol)
                        .font(.title3)
                        .foregroundStyle(iconTint(tint))
                        .frame(width: 30, height: 30)
                        .background(iconTint(tint).opacity(0.14), in: RoundedRectangle(cornerRadius: 8))
                        .accessibilityHidden(true)
                    Spacer()
                    if action != nil {
                        Image(systemName: "chevron.right")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.tertiary)
                            .opacity(hovering ? 1 : 0.4)
                            .accessibilityHidden(true)
                    }
                }
                Text(value)
                    .font(.system(size: 26, weight: .bold, design: .rounded))
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
                Text(title)
                    .font(.callout.weight(.medium))
                    .foregroundStyle(.primary)
                if let detail {
                    Text(detail)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2, reservesSpace: true)
                }
            }
            // Fill the grid row and pin the content to the top, so cards in one row line up.
            .frame(maxWidth: .infinity, minHeight: 118, maxHeight: .infinity, alignment: .topLeading)
            .padding(14)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(hovering ? tint.opacity(0.5) : Color.primary.opacity(0.06)))
            .scaleEffect(hovering && action != nil ? 1.015 : 1)
            .animation(.easeOut(duration: 0.15), value: hovering)
            .contentShape(RoundedRectangle(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .disabled(action == nil)
        .accessibilityElement(children: .combine)
        .accessibilityHint(action != nil ? "Shows the details" : "")
    }
}

/// Yellow is hard to read on a light background, so icons that ask for it get orange instead.
func iconTint(_ tint: Color) -> Color {
    tint == .yellow ? .orange : tint
}

/// A friendly empty state with an SF Symbol.
struct EmptyStateView: View {
    let symbol: String
    let title: String
    let message: String

    var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: symbol)
        } description: {
            Text(message)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// A banner across the top of the results.
struct Banner: View {
    let symbol: String
    let text: String
    var tint: Color = .accentColor
    var buttonTitle: String? = nil
    var action: (() -> Void)? = nil

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol).foregroundStyle(iconTint(tint)).font(.body.weight(.semibold))
                .accessibilityHidden(true)
            Text(text).font(.callout)
            Spacer(minLength: 8)
            if let buttonTitle, let action {
                Button(buttonTitle, action: action).controlSize(.small)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(iconTint(tint).opacity(0.10), in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(iconTint(tint).opacity(0.25)))
        .accessibilityElement(children: .contain)
    }
}

/// A section header inside a list, with a count.
struct SectionTitle: View {
    let title: String
    var count: Int? = nil
    var subtitle: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 6) {
                Text(title).font(.headline)
                if let count { Text(count.formatted()).font(.headline).foregroundStyle(.secondary) }
            }
            if let subtitle { Text(subtitle).font(.callout).foregroundStyle(.secondary) }
        }
    }
}

/// A path that is easy to read: folder in grey, name in the normal colour.
struct PathText: View {
    let path: String
    var font: Font = .callout

    var body: some View {
        let ns = path as NSString
        let dir = ns.deletingLastPathComponent
        (Text(dir.isEmpty ? "" : dir + "/").foregroundStyle(.secondary) + Text(ns.lastPathComponent))
            .font(font)
            .lineLimit(2)
            .truncationMode(.middle)
            .textSelection(.enabled)
            .help(path)
    }
}

/// "Before → After" in two rows.
struct BeforeAfter: View {
    let before: String
    let after: String
    var changed: Bool { before != after }

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Image(systemName: "minus.circle.fill").foregroundStyle(changed ? .red.opacity(0.8) : .secondary).font(.caption)
                    .accessibilityLabel(changed ? "Before" : "Name")
                PathText(path: before, font: .callout.monospaced())
                    .strikethrough(changed, color: .red.opacity(0.4))
            }
            if changed {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: "plus.circle.fill").foregroundStyle(.green).font(.caption)
                        .accessibilityLabel("After")
                    PathText(path: after, font: .callout.monospaced())
                }
            }
        }
    }
}

/// The promise shown on every confirmation.
struct SafetyPromise: View {
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "lock.shield.fill").font(.title2).foregroundStyle(.green)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text("Nothing is deleted.").font(.callout.weight(.semibold))
                Text("Removed files go to the holding folder next to your library, and every change can be undone.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.green.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
    }
}

/// A keyed checkbox that reads "on = will be changed".
/// `label` is not shown, but VoiceOver reads it, so give it the thing the box changes
/// ("Move Heat (1995).mkv to the holding folder").
struct IncludeToggle: View {
    @Binding var isOn: Bool
    var help: String
    var label: String = String(localized: "Include")

    var body: some View {
        Toggle(isOn: $isOn) { Text(label) }
            .toggleStyle(.checkbox)
            .labelsHidden()
            .help(help)
    }
}

/// A grid row of "label value" facts for a copy.
struct Fact: View {
    let symbol: String
    let text: String

    var body: some View {
        Label(text, systemImage: symbol)
            .labelStyle(.titleAndIcon)
            .font(.caption)
            .foregroundStyle(.secondary)
            .lineLimit(1)
    }
}

/// A poster loaded from the library folder (only when it is reachable).
struct PosterImage: View {
    let url: URL?
    let title: String
    var tint: Color = .accentColor
    @State private var image: NSImage?

    var body: some View {
        ZStack {
            if let image {
                Image(nsImage: image).resizable().aspectRatio(contentMode: .fill)
            } else {
                LinearGradient(colors: [tint.opacity(0.85), tint.opacity(0.45)], startPoint: .topLeading, endPoint: .bottomTrailing)
                VStack(spacing: 6) {
                    Image(systemName: "film.stack").font(.title).accessibilityHidden(true)
                    Text(title)
                        .font(.caption.weight(.semibold))
                        .multilineTextAlignment(.center)
                        .lineLimit(3)
                        .padding(.horizontal, 6)
                }
                .foregroundStyle(.white.opacity(0.95))
            }
        }
        .aspectRatio(2.0 / 3.0, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Poster for \(title)")
        .shadow(color: .black.opacity(0.18), radius: 4, y: 2)
        .task(id: url) {
            guard let url else { return }
            let loaded = await Task.detached(priority: .utility) { () -> NSImage? in
                guard let img = NSImage(contentsOf: url) else { return nil }
                return img
            }.value
            image = loaded
        }
    }
}

/// Shared view-model access.
extension View {
    func cardBackground() -> some View {
        self
            .padding(14)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(Color.primary.opacity(0.06)))
    }
}
