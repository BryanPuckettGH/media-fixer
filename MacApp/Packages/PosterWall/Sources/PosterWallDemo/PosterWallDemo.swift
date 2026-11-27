import AppKit
@_spi(Snapshot) import PosterWall
import SwiftUI

/// Renders PosterWall previews to PNG (light and dark).
///
///     PosterWallDemo [output folder] [sample library folder]
///
/// Writes posterwall-light.png, posterwall-dark.png and posterwall-states-{light,dark}.png.
@main
struct PosterWallDemo {
    @MainActor
    static func main() async {
        let arguments = CommandLine.arguments
        let output = URL(fileURLWithPath: arguments.count > 1 ? arguments[1] : "PosterWallPreviews", isDirectory: true)
        let assets = arguments.count > 2
            ? URL(fileURLWithPath: arguments[2], isDirectory: true)
            : output.appendingPathComponent("posterwall-sample-library", isDirectory: true)
        try? FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: assets, withIntermediateDirectories: true)

        _ = NSApplication.shared
        NSApp.setActivationPolicy(.prohibited)

        let library = SampleLibrary.make(in: assets)
        let itemCount = library.sections.reduce(0) { $0 + $1.items.count }
        print("Sample library: \(itemCount) titles, \(library.posterFiles.count) generated posters in \(assets.path)")

        // Compile-proof of the public initialisers (EmptyView menu inference).
        _ = PosterWall(sections: library.sections)
        _ = PosterWall(items: library.sections[0].items)

        await cancellationSmokeTest(files: library.posterFiles)

        PosterThumbnailCache.removeAll()
        let start = Date()
        await PosterThumbnailCache.preload(library.posterFiles + [assets.appendingPathComponent("missing/poster.jpg")])
        print(String(format: "Preloaded thumbnails in %.2f s", Date().timeIntervalSince(start)))

        // Full wall: hp-4 drawn as hovered (lift + title reveal), hp-2 and dk-2 selected.
        let wall = PosterWall(sections: library.sections, selection: .constant(["hp-2", "dk-2"])) { _ in
            Button("Show in Finder") {}
            Button("Keep This Copy") {}
        }
        ._snapshot(hovering: ["hp-4"])

        for dark in [false, true] {
            let name = dark ? "posterwall-dark.png" : "posterwall-light.png"
            render(wall, width: 1080, dark: dark, to: output.appendingPathComponent(name))
        }

        // Close-up strip: normal, hovered, selected, placeholder; then the `.onHover` caption style.
        let all = library.sections.flatMap(\.items)
        let pick = ["m-br2049", "hp-1", "hp-3", "m-eeaao"].compactMap { id in all.first { $0.id == id } }
        let strip = VStack(alignment: .leading, spacing: 6) {
            label("captions: .below  ·  normal · hovered (lift) · selected · placeholder")
            PosterWall(items: pick, selection: .constant(["hp-3"]), minimumPosterWidth: 170)
                ._snapshot(hovering: ["hp-1"])
            label("captions: .onHover  ·  clean wall; hovered and selected posters reveal their titles")
            PosterWall(items: pick, selection: .constant(["m-eeaao"]), minimumPosterWidth: 170, captions: .onHover)
                ._snapshot(hovering: ["hp-1"])
            label("empty wall  ·  every section empty")
            PosterWall(sections: [PosterSection(title: "Harry Potter", items: [])])
                ._snapshot()
                .frame(height: 190)
        }
        .padding(.top, 14)
        for dark in [false, true] {
            let name = dark ? "posterwall-states-dark.png" : "posterwall-states-light.png"
            render(strip, width: 860, dark: dark, to: output.appendingPathComponent(name))
        }
    }

    private static func label(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 12, weight: .medium, design: .monospaced))
            .foregroundStyle(.secondary)
            .padding(.horizontal, 26)
            .padding(.top, 8)
    }

    /// Fires 200 thumbnail requests at a cold cache (4 decode slots, so most of them are still
    /// queued) and cancels them 2 ms later, three times over. Every request must settle: a leaked
    /// continuation would hang here, and the caller runs this under an alarm.
    private static func cancellationSmokeTest(files: [URL]) async {
        let start = Date()
        for _ in 0..<3 {
            PosterThumbnailCache.removeAll()
            let task = Task {
                await withTaskGroup(of: Void.self) { group in
                    for _ in 0..<20 {
                        group.addTask { await PosterThumbnailCache.preload(files) }
                    }
                }
            }
            try? await Task.sleep(nanoseconds: 2_000_000)
            task.cancel()
            await task.value
        }
        print(String(format: "Cancellation smoke test: 3 × %d requests cancelled mid-flight, all settled in %.3f s",
                     files.count * 20, Date().timeIntervalSince(start)))
    }

    @MainActor
    private static func render<Content: View>(_ content: Content, width: CGFloat, dark: Bool, to url: URL) {
        let background = dark
            ? Color(red: 0.114, green: 0.114, blue: 0.125)
            : Color(red: 0.965, green: 0.965, blue: 0.972)
        let view = content
            .frame(width: width)
            .background(background)
            .environment(\.colorScheme, dark ? .dark : .light)
        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        renderer.proposedSize = ProposedViewSize(width: width, height: nil)
        var image: CGImage?
        if let appearance = NSAppearance(named: dark ? .darkAqua : .aqua) {
            appearance.performAsCurrentDrawingAppearance { image = renderer.cgImage }
        } else {
            image = renderer.cgImage
        }
        guard let image,
              let destination = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil)
        else {
            print("Could not render \(url.lastPathComponent)")
            return
        }
        CGImageDestinationAddImage(destination, image, nil)
        if CGImageDestinationFinalize(destination) {
            print("Wrote \(url.path) (\(image.width)×\(image.height))")
        }
    }
}
