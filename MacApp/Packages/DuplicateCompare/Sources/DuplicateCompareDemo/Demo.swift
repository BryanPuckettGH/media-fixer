import AppKit
import DuplicateCompare
import SwiftUI
import UniformTypeIdentifiers

// Renders DuplicateCompare with realistic sample data to PNG files (light and dark, scale 2).
//
//   swift run --package-path <package> --scratch-path <build dir> DuplicateCompareDemo [output-folder]
//
// Writes DuplicateCompare-light.png / -dark.png (wide cards + compact rows) and
// DuplicateCompare-narrow-light.png / -dark.png (a narrow card, where copies stack as rows).

// MARK: - Sample data

enum Sample {
    static let library = "/Volumes/Plex Media/Movies"

    /// 4K vs 1080p vs 720p.
    static let chamberOfSecrets: [DuplicateCopy] = [
        DuplicateCopy(
            id: "hp2-1080",
            path: "\(library)/Harry Potter and the Chamber of Secrets 2002 1080p/Harry.Potter.and.the.Chamber.of.Secrets.2002.1080p.BluRay.x264.mkv",
            resolutionLabel: "1080p", width: 1920, height: 800,
            hdr: nil, codec: "H.264", bitrateMbps: 10.4,
            sizeBytes: 12_558_000_000, durationSeconds: 9_660,
            decision: .remove, reason: "1080p copy; the 4K copy is kept"),
        DuplicateCopy(
            id: "hp2-2160",
            path: "\(library)/Harry Potter/Harry Potter and the Chamber of Secrets (2002)/Harry Potter and the Chamber of Secrets (2002).mkv",
            resolutionLabel: "4K", width: 3840, height: 1600,
            hdr: "HDR10", codec: "HEVC", bitrateMbps: 48.6,
            sizeBytes: 58_700_000_000, durationSeconds: 9_660,
            decision: .keep, reason: "Best picture: 4K with HDR"),
        DuplicateCopy(
            id: "hp2-720",
            path: "\(library)/Old Rips/Harry Potter 2 (720p).mp4",
            resolutionLabel: "720p", width: 1280, height: 544,
            hdr: nil, codec: "H.264", bitrateMbps: 3.9,
            sizeBytes: 4_709_000_000, durationSeconds: 9_640,
            decision: .remove, reason: "720p copy; the 4K copy is kept"),
    ]

    /// Two 1080p copies with different bitrates.
    static let inception: [DuplicateCopy] = [
        DuplicateCopy(
            id: "inception-bluray",
            path: "\(library)/Inception (2010)/Inception (2010).mkv",
            resolutionLabel: "1080p", width: 1920, height: 800,
            hdr: nil, codec: "HEVC", bitrateMbps: 14.2,
            sizeBytes: 15_762_000_000, durationSeconds: 8_880,
            decision: .keep, reason: "Same 1080p picture with a much higher bitrate (14.2 vs 4.1 Mb/s)"),
        DuplicateCopy(
            id: "inception-web",
            path: "\(library)/Inception.2010.1080p.WEB/Inception.2010.1080p.WEB.h264.mp4",
            resolutionLabel: "1080p", width: 1920, height: 800,
            hdr: nil, codec: "H.264", bitrateMbps: 4.1,
            sizeBytes: 4_551_000_000, durationSeconds: 8_880,
            decision: .remove, reason: "Same 1080p quality but lower bitrate (4.1 vs 14.2 Mb/s)"),
    ]

    /// A "check" case: the running times differ by 50 minutes.
    static let fellowship: [DuplicateCopy] = [
        DuplicateCopy(
            id: "lotr1-a",
            path: "\(library)/The Lord of the Rings/The Fellowship of the Ring (2001)/The Lord of the Rings - The Fellowship of the Ring (2001).mkv",
            resolutionLabel: "1080p", width: 1920, height: 800,
            hdr: nil, codec: "HEVC", bitrateMbps: 9.8,
            sizeBytes: 13_083_000_000, durationSeconds: 10_680,
            decision: .keep, reason: "Higher bitrate (9.8 vs 8.1 Mb/s)"),
        DuplicateCopy(
            id: "lotr1-b",
            path: "\(library)/LOTR Fellowship 2001/LOTR.Fellowship.of.the.Ring.2001.1080p.mkv",
            resolutionLabel: "1080p", width: 1920, height: 800,
            hdr: nil, codec: "H.264", bitrateMbps: 8.1,
            sizeBytes: 13_851_000_000, durationSeconds: 13_680,
            decision: .check, reason: "Runs 50 min longer than the kept copy. It may be the Extended Edition, so it was left alone."),
    ]

    static let toyStory3: [DuplicateCopy] = [
        DuplicateCopy(
            id: "ts3-1080", path: "\(library)/Toy Story 3 (2010)/Toy Story 3 (2010).mkv",
            resolutionLabel: "1080p", width: 1920, height: 1080, codec: "H.264", bitrateMbps: 11.2,
            sizeBytes: 8_620_000_000, durationSeconds: 6_180, decision: .keep, reason: "Best picture: 1080p"),
        DuplicateCopy(
            id: "ts3-720", path: "\(library)/Toy Story 3 720p/toy.story.3.2010.720p.mp4",
            resolutionLabel: "720p", width: 1280, height: 720, codec: "H.264", bitrateMbps: 3.6,
            sizeBytes: 2_910_000_000, durationSeconds: 6_180, decision: .remove, reason: "720p copy; a 1080p copy is kept"),
    ]

    static let bladeRunner: [DuplicateCopy] = [
        DuplicateCopy(
            id: "br2049-dv", path: "\(library)/Blade Runner 2049 (2017)/Blade Runner 2049 (2017).mkv",
            resolutionLabel: "4K", width: 3840, height: 1606, hdr: "Dolby Vision", codec: "HEVC", bitrateMbps: 61.3,
            sizeBytes: 75_100_000_000, durationSeconds: 9_840, decision: .keep, reason: "Best picture: 4K with Dolby Vision"),
        DuplicateCopy(
            id: "br2049-hdr", path: "\(library)/Blade Runner 2049 4K/Blade.Runner.2049.2017.2160p.HDR.mkv",
            resolutionLabel: "4K", width: 3840, height: 1606, hdr: "HDR10", codec: "HEVC", bitrateMbps: 32.0,
            sizeBytes: 39_400_000_000, durationSeconds: 9_840, decision: .remove, reason: "Same 4K quality but lower bitrate (32.0 vs 61.3 Mb/s)"),
    ]

    /// A TV episode where one copy could not be read (unknown size, codec, bitrate, running time).
    static let officeEpisode: [DuplicateCopy] = [
        DuplicateCopy(
            id: "office-s02e04-a", path: "/Volumes/Plex Media/TV Shows/The Office (US)/Season 02/The Office (US) - S02E04 - The Fire.mkv",
            resolutionLabel: "1080p", width: 1920, height: 1080, codec: "H.264", bitrateMbps: 6.2,
            sizeBytes: 1_023_000_000, durationSeconds: 1_320, decision: .keep, reason: "The only copy that plays"),
        DuplicateCopy(
            id: "office-s02e04-b", path: "/Volumes/Plex Media/TV Shows/Downloads/the.office.us.s02e04.part",
            resolutionLabel: "?", width: 0, height: 0, codec: nil, bitrateMbps: nil,
            sizeBytes: 311_000_000, durationSeconds: nil, decision: .check,
            reason: "Plex Fixer could not read this file. It may be damaged or still downloading."),
    ]
}

// MARK: - Preview sheets

private struct SheetLabel: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text.uppercased())
            .font(.system(size: 11, weight: .semibold))
            .tracking(0.8)
            .foregroundStyle(.secondary)
    }
}

/// Wide window: copies side by side, then the compact rows.
struct WideSheet: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            SheetLabel("DuplicateCompareCard \u{00B7} wide (copies side by side)")
            DuplicateCompareCard(
                title: "Harry Potter and the Chamber of Secrets", year: 2002,
                copies: Sample.chamberOfSecrets,
                included: .constant(["hp2-1080", "hp2-720"]),
                onReveal: { print("reveal \($0)") })
            DuplicateCompareCard(
                title: "Inception", year: 2010,
                copies: Sample.inception,
                included: .constant(["inception-web"]),
                onReveal: { print("reveal \($0)") })
            DuplicateCompareCard(
                title: "The Lord of the Rings: The Fellowship of the Ring", year: 2001,
                copies: Sample.fellowship,
                included: .constant([]),
                onReveal: { print("reveal \($0)") })

            SheetLabel("DuplicateCompareRow \u{00B7} compact, for long lists")
            RowList()
        }
        .padding(32)
    }
}

/// The rows inside an inset, grouped-list style container (the row itself draws no background).
private struct RowList: View {
    @Environment(\.colorScheme) private var scheme

    private let groups: [(String, Int, [DuplicateCopy])] = [
        ("Harry Potter and the Chamber of Secrets", 2002, Sample.chamberOfSecrets),
        ("Inception", 2010, Sample.inception),
        ("The Lord of the Rings: The Fellowship of the Ring", 2001, Sample.fellowship),
        ("Toy Story 3", 2010, Sample.toyStory3),
        ("Blade Runner 2049", 2017, Sample.bladeRunner),
    ]

    /// One set for the whole list: Harry Potter is only partly approved, Blade Runner not at all.
    private let approved: Set<String> = ["hp2-720", "inception-web", "ts3-720"]

    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(groups.enumerated()), id: \.offset) { index, group in
                if index > 0 {
                    Rectangle()
                        .fill(scheme == .dark ? Color.white.opacity(0.08) : Color.black.opacity(0.07))
                        .frame(height: 1)
                        .padding(.leading, 42)
                }
                DuplicateCompareRow(
                    title: group.0, year: group.1, copies: group.2,
                    included: .constant(approved))
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 6)
        .background(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(scheme == .dark ? Color(red: 0.115, green: 0.115, blue: 0.127) : Color.white)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .strokeBorder(scheme == .dark ? Color.white.opacity(0.10) : Color.black.opacity(0.08), lineWidth: 1)
        )
    }
}

/// Narrow window: ViewThatFits falls back to one row per copy.
struct NarrowSheet: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SheetLabel("Narrow window \u{00B7} copies stack as rows")
            DuplicateCompareCard(
                title: "Harry Potter and the Chamber of Secrets", year: 2002,
                copies: Sample.chamberOfSecrets,
                included: .constant(["hp2-720"]),
                onReveal: { print("reveal \($0)") })
        }
        .padding(24)
    }
}

/// Edge cases: a long HDR name, an unreadable copy with unknown values, a very narrow card.
struct EdgeSheet: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            SheetLabel("Edge cases \u{00B7} Dolby Vision, unreadable copy, very narrow card")
            DuplicateCompareCard(
                title: "Blade Runner 2049", year: 2017,
                copies: Sample.bladeRunner,
                included: .constant([]),
                onReveal: { print("reveal \($0)") })
            HStack(alignment: .top, spacing: 20) {
                DuplicateCompareCard(
                    title: "The Office \u{00B7} S02E04 \u{00B7} The Fire",
                    copies: Sample.officeEpisode,
                    included: .constant([]))
                    .frame(width: 556)
                DuplicateCompareCard(
                    title: "Toy Story 3", year: 2010,
                    copies: Sample.toyStory3,
                    included: .constant(["ts3-720"]),
                    onReveal: { print("reveal \($0)") })
                    .frame(width: 360)
            }
        }
        .padding(32)
    }
}

// MARK: - Rendering

@MainActor
private func render<V: View>(_ view: V, width: CGFloat, scheme: ColorScheme, to url: URL) -> Bool {
    let page = scheme == .dark
        ? Color(red: 0.055, green: 0.055, blue: 0.065)
        : Color(red: 0.937, green: 0.937, blue: 0.95)
    let content = view
        .frame(width: width)
        .background(page)
        .environment(\.colorScheme, scheme)

    let renderer = ImageRenderer(content: content)
    renderer.scale = 2
    renderer.proposedSize = ProposedViewSize(width: width, height: nil)
    guard let image = renderer.cgImage,
          let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)
    else {
        FileHandle.standardError.write(Data("Could not render \(url.lastPathComponent)\n".utf8))
        return false
    }
    CGImageDestinationAddImage(destination, image, nil)
    let ok = CGImageDestinationFinalize(destination)
    print("\(ok ? "wrote" : "FAILED") \(url.path) (\(image.width)x\(image.height))")
    return ok
}

@main
struct DuplicateCompareDemo {
    @MainActor
    static func main() {
        _ = NSApplication.shared

        let defaultFolder = NSTemporaryDirectory() + "previews"
        let folder = URL(fileURLWithPath: CommandLine.arguments.dropFirst().first ?? defaultFolder, isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        } catch {
            FileHandle.standardError.write(Data("Cannot create \(folder.path): \(error)\n".utf8))
            exit(1)
        }

        var ok = true
        for scheme in [ColorScheme.light, .dark] {
            let suffix = scheme == .dark ? "dark" : "light"
            ok = render(WideSheet(), width: 1000, scheme: scheme,
                        to: folder.appendingPathComponent("DuplicateCompare-\(suffix).png")) && ok
            ok = render(NarrowSheet(), width: 560, scheme: scheme,
                        to: folder.appendingPathComponent("DuplicateCompare-narrow-\(suffix).png")) && ok
            ok = render(EdgeSheet(), width: 1000, scheme: scheme,
                        to: folder.appendingPathComponent("DuplicateCompare-edge-\(suffix).png")) && ok
        }
        exit(ok ? 0 : 1)
    }
}
