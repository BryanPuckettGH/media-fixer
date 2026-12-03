import PlexFixerKit
import SwiftUI

/// "How do you watch your movies and shows?" Shown on first launch; the choice is the
/// @AppStorage("target") value that scans pass to the engine as --target.
struct TargetPickerView: View {
    var isFirstLaunch = false
    @AppStorage(SettingsKey.target) private var target = MediaTarget.plex.rawValue
    @AppStorage("targetChosen") private var targetChosen = false
    @Environment(\.dismiss) private var dismiss

    private let columns = [GridItem(.adaptive(minimum: 190), spacing: 12)]

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 4) {
                Text("How do you watch your movies and shows?").font(.title2.weight(.bold))
                Text("Media Fixer names and organizes your files the way your player likes them. You can change this later in Settings.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            LazyVGrid(columns: columns, spacing: 12) {
                ForEach(MediaTarget.allCases) { t in card(t) }
            }
            HStack {
                Spacer()
                Button("Continue") { targetChosen = true; dismiss() }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
            }
        }
        .padding(26)
        .frame(width: 640)
        .interactiveDismissDisabled(isFirstLaunch)
    }

    private func card(_ t: MediaTarget) -> some View {
        let selected = target == t.rawValue
        return Button { target = t.rawValue } label: {
            VStack(alignment: .leading, spacing: 8) {
                Image(systemName: t.symbol).font(.system(size: 26)).foregroundStyle(selected ? Color.accentColor : .secondary)
                    .frame(height: 36, alignment: .leading)
                    .accessibilityHidden(true)
                Text(t.title).font(.headline)
                Text(t.detail).font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, minHeight: 120, alignment: .topLeading)
            .padding(14)
            .background(selected ? Color.accentColor.opacity(0.12) : Color.secondary.opacity(0.08),
                        in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(selected ? Color.accentColor : .clear, lineWidth: 2))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}
