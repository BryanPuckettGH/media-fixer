import AppKit
import SwiftUI
@_spi(TreeDiffSnapshot) import TreeDiff

// Renders TreeDiffView with a realistic messy-to-tidy library into PNG files:
//   swift run --package-path <TreeDiff> --scratch-path <scratch>/build-TreeDiff TreeDiffDemo [output folder]

enum DemoData {
    /// A messy download folder tidied into Plex layout: the Harry Potter films gathered into
    /// one collection folder, YTS-style folder names cleaned up, junk sent to the holding
    /// folder, and subtitles renamed to match their films.
    static func messyLibrary() -> [TreeDiffChange] {
        var out: [TreeDiffChange] = []
        func add(_ kind: TreeDiffChange.Kind, _ before: String, _ after: String, _ note: String? = nil, folder: Bool? = nil) {
            out.append(TreeDiffChange(id: "op-\(out.count + 1)", before: before, after: after, kind: kind, note: note, isFolder: folder))
        }

        // Harry Potter: eight films from all over the place, gathered into one collection.
        add(.create, "", "Harry Potter", "Collection: all 8 films together", folder: true)
        let hp: [(title: String, year: Int, messyFolder: String?, messyFile: String, ext: String, tag: String)] = [
            ("Harry Potter and the Sorcerer's Stone", 2001, "Harry.Potter.and.the.Sorcerers.Stone.2001.1080p.BluRay.x264-[YTS.MX]",
             "Harry.Potter.and.the.Sorcerers.Stone.2001.1080p.BluRay.x264-[YTS.MX]", "mp4", "1080p"),
            ("Harry Potter and the Chamber of Secrets", 2002, nil,
             "Harry.Potter.and.the.Chamber.of.Secrets.2002.1080p.BrRip.x264.YIFY", "mp4", "1080p"),
            ("Harry Potter and the Prisoner of Azkaban", 2004, "Harry Potter 3 - Prisoner of Azkaban (2004)",
             "HP3.Prisoner.of.Azkaban.1080p", "mkv", "1080p"),
            ("Harry Potter and the Goblet of Fire", 2005, "Harry.Potter.and.the.Goblet.of.Fire.2005.1080p.BluRay.x264-[YTS.AG]",
             "Harry.Potter.and.the.Goblet.of.Fire.2005.1080p.BluRay.x264-[YTS.AG]", "mp4", "1080p"),
            ("Harry Potter and the Order of the Phoenix", 2007, "Harry Potter and the Order of the Phoenix 2007 1080p BluRay x264 AAC - Ozlem",
             "Harry Potter and the Order of the Phoenix 2007 1080p BluRay x264 AAC - Ozlem", "mp4", "1080p"),
            ("Harry Potter and the Half-Blood Prince", 2009, "Harry.Potter.and.the.Half-Blood.Prince.2009.1080p.BluRay.x264-[YTS.AG]",
             "Harry.Potter.and.the.Half-Blood.Prince.2009.1080p.BluRay.x264-[YTS.AG]", "mp4", "1080p"),
            ("Harry Potter and the Deathly Hallows - Part 1", 2010, "Harry.Potter.and.the.Deathly.Hallows.Part.1.2010.1080p.BluRay.x264-[YTS.LT]",
             "Harry.Potter.and.the.Deathly.Hallows.Part.1.2010.1080p.BluRay.x264-[YTS.LT]", "mp4", "1080p"),
            ("Harry Potter and the Deathly Hallows - Part 2", 2011, "Harry.Potter.and.the.Deathly.Hallows.Part.2.2011.2160p.UHD.BluRay.x265-[YTS.MX]",
             "Harry.Potter.and.the.Deathly.Hallows.Part.2.2011.2160p.UHD.BluRay.x265-[YTS.MX]", "mkv", "4K HDR"),
        ]
        for film in hp {
            let folder = "Harry Potter/\(film.title) (\(film.year))"
            let stem = "\(film.title) (\(film.year)) [\(film.tag)]"
            add(.create, "", folder, folder: true)
            let src = film.messyFolder.map { "\($0)/" } ?? ""
            add(.move, "\(src)\(film.messyFile).\(film.ext)", "\(folder)/\(stem).\(film.ext)")
            if film.year == 2001 || film.year == 2005 || film.year == 2011 {
                add(.move, "\(src)\(film.messyFile).srt", "\(folder)/\(stem).en.srt", "Subtitles renamed to match the film")
            }
            if let messy = film.messyFolder {
                if messy.contains("YTS") {
                    add(.move, "\(messy)/poster.jpg", "\(folder)/poster.jpg")
                    add(.remove, "\(messy)/www.YTS.MX.jpg", "", "Download-site advert")
                }
                if film.year == 2004 {
                    add(.move, "\(messy)/HP3.Prisoner.of.Azkaban.1080p.nfo", "\(folder)/\(film.title) (\(film.year)).nfo")
                }
            }
        }
        add(.remove, "Harry Potter and the Chamber of Secrets (2002) [720p]/Harry Potter and the Chamber of Secrets (2002) [720p].mkv", "",
            "Duplicate: keeping the sharper 1080p copy")

        // Single films with download-site names.
        add(.rename, "Inception.2010.1080p.BluRay.x264-[YTS.AM]/Inception.2010.1080p.BluRay.x264-[YTS.AM].mp4",
            "Inception (2010)/Inception (2010) [1080p].mp4")
        add(.move, "Inception.2010.1080p.BluRay.x264-[YTS.AM]/Subs/English.srt", "Inception (2010)/Inception (2010) [1080p].en.srt",
            "Subtitles renamed to match the film")
        add(.move, "Inception.2010.1080p.BluRay.x264-[YTS.AM]/Subs/Spanish.srt", "Inception (2010)/Inception (2010) [1080p].es.srt")
        add(.rename, "Inception.2010.1080p.BluRay.x264-[YTS.AM]/Inception.2010.1080p.BluRay.x264-[YTS.AM].jpg", "Inception (2010)/poster.jpg")
        add(.remove, "Inception.2010.1080p.BluRay.x264-[YTS.AM]/www.YTS.AM.jpg", "", "Download-site advert")
        add(.remove, "Inception 2010 720p/Inception.2010.720p.avi", "", "Duplicate: keeping the sharper 1080p copy")

        add(.rename, "Arrival.2016.2160p.UHD.BluRay.x265.10bit.HDR.DTS-HD.MA.5.1-SWTYBLZ/Arrival.2016.2160p.UHD.BluRay.x265.10bit.HDR.DTS-HD.MA.5.1-SWTYBLZ.mkv",
            "Arrival (2016)/Arrival (2016) [4K HDR].mkv")
        add(.rename, "Arrival.2016.2160p.UHD.BluRay.x265.10bit.HDR.DTS-HD.MA.5.1-SWTYBLZ/Arrival.2016.2160p.UHD.BluRay.x265.10bit.HDR.DTS-HD.MA.5.1-SWTYBLZ.nfo",
            "Arrival (2016)/Arrival (2016).nfo")
        add(.remove, "Arrival.2016.2160p.UHD.BluRay.x265.10bit.HDR.DTS-HD.MA.5.1-SWTYBLZ/Sample/arrival.sample.mkv", "", "Sample clip, not the film")

        add(.rename, "Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265-FLUX/Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265-FLUX.mkv",
            "Dune Part Two (2024)/Dune Part Two (2024) [4K HDR].mkv")
        add(.remove, "Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265-FLUX/RARBG.txt", "", "Download-site junk")

        add(.move, "amelie.2001.1080p.bluray.x264.mkv", "Amélie (2001)/Amélie (2001) [1080p].mkv", "Loose file given its own folder")
        add(.move, "amelie.2001.1080p.bluray.x264.fr.srt", "Amélie (2001)/Amélie (2001) [1080p].fr.srt")

        // Already tidy: stays exactly as it is.
        for (title, tag, extras) in [("The Matrix (1999)", "1080p", ["poster.jpg", "The Matrix (1999).nfo"]),
                                     ("Interstellar (2014)", "4K HDR", ["poster.jpg", "fanart.jpg"]),
                                     ("Spirited Away (2001)", "1080p", ["poster.jpg"])] {
            let ext = "mkv"
            add(.unchanged, "\(title)/\(title) [\(tag)].\(ext)", "\(title)/\(title) [\(tag)].\(ext)")
            for e in extras { add(.unchanged, "\(title)/\(e)", "\(title)/\(e)") }
        }

        // Loose junk in the top folder.
        add(.remove, "Thumbs.db", "", "Windows thumbnail cache")
        add(.remove, "Downloaded From YTS.txt", "", "Download-site junk")
        return out
    }

    /// A big synthetic library for timing (about `count` changes).
    static func bigLibrary(count: Int) -> [TreeDiffChange] {
        var out: [TreeDiffChange] = []
        out.reserveCapacity(count)
        var n = 0
        var film = 0
        while out.count < count {
            film += 1
            let year = 1950 + film % 75
            let title = "Film Number \(film)"
            let messy = "Film.Number.\(film).\(year).1080p.BluRay.x264-[YTS.MX]"
            let tidy = film % 9 == 0 ? "Collection \(film / 90)/\(title) (\(year))" : "\(title) (\(year))"
            func add(_ kind: TreeDiffChange.Kind, _ b: String, _ a: String) {
                n += 1
                out.append(TreeDiffChange(id: "big-\(n)", before: b, after: a, kind: kind))
            }
            switch film % 4 {
            case 0:
                add(.unchanged, "\(title) (\(year))/\(title) (\(year)).mkv", "\(title) (\(year))/\(title) (\(year)).mkv")
                add(.unchanged, "\(title) (\(year))/poster.jpg", "\(title) (\(year))/poster.jpg")
            default:
                add(.move, "\(messy)/\(messy).mp4", "\(tidy)/\(title) (\(year)) [1080p].mp4")
                add(.move, "\(messy)/\(messy).srt", "\(tidy)/\(title) (\(year)) [1080p].en.srt")
                add(.remove, "\(messy)/www.YTS.MX.jpg", "")
            }
        }
        return out
    }
}

struct DemoCanvas: View {
    let scheme: ColorScheme
    let changes: [TreeDiffChange]
    let options: TreeDiffOptions
    var isStatic = true
    var width: CGFloat = 900

    var body: some View {
        TreeDiffView(changes: changes, options: options)
            .padding(28)
            .frame(width: width)
            .background(scheme == .dark ? Color(red: 0.086, green: 0.086, blue: 0.094) : Color(red: 0.949, green: 0.949, blue: 0.962))
            .treeDiffStaticRendering(isStatic)
            .environment(\.colorScheme, scheme)
    }
}

@main
struct TreeDiffDemoMain {
    @MainActor
    static func main() {
        _ = NSApplication.shared
        let args = CommandLine.arguments.dropFirst()
        let outDir = URL(fileURLWithPath: args.first(where: { !$0.hasPrefix("--") }) ?? NSTemporaryDirectory() + "previews",
                         isDirectory: true)
        try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        if args.contains("--live") {
            // The real, interactive view (scroll view, lazy rows, text field) drawn in a
            // window that is never shown on screen. Checks the path the app actually uses.
            var ok = true
            let options = TreeDiffOptions(initialExpansion: .paths(["Harry Potter/Harry Potter and the Sorcerer's Stone (2001)"]))
            for (scheme, suffix) in [(ColorScheme.light, "light"), (.dark, "dark")] {
                ok = renderLive(DemoCanvas(scheme: scheme, changes: DemoData.messyLibrary(), options: options, isStatic: false)
                                    .frame(height: 760),
                                scheme: scheme, size: CGSize(width: 900, height: 760),
                                to: outDir.appendingPathComponent("treediff-live-\(suffix).png")) && ok
            }
            exit(ok ? 0 : 1)
        }

        let messy = DemoData.messyLibrary()
        let overview = TreeDiffOptions(initialExpansion: .paths([
            "Harry Potter/Harry Potter and the Sorcerer's Stone (2001)",
            "Inception (2010)",
        ]))
        let search = TreeDiffOptions(initialExpansion: .collapsed, showsOnlyChanges: true, initialSearch: "deathly")
        // A narrow pane (about the width of a split-view detail column): truncation and
        // the compact toolbar.
        let narrow = TreeDiffOptions(initialExpansion: .paths(["Inception (2010)"]), showsOnlyChanges: true)
        // Empty states: a search with no matches, and a library with nothing to change.
        let noMatch = TreeDiffOptions(initialSearch: "godfather")
        let tidyOnly = TreeDiffOptions(showsOnlyChanges: true)
        let tidyLibrary = messy.filter { $0.kind == .unchanged }

        var ok = true
        for (scheme, suffix) in [(ColorScheme.light, "light"), (.dark, "dark")] {
            ok = render(DemoCanvas(scheme: scheme, changes: messy, options: overview), scheme: scheme,
                        to: outDir.appendingPathComponent("treediff-\(suffix).png")) && ok
            ok = render(DemoCanvas(scheme: scheme, changes: messy, options: search), scheme: scheme,
                        to: outDir.appendingPathComponent("treediff-search-\(suffix).png")) && ok
            ok = render(DemoCanvas(scheme: scheme, changes: messy, options: narrow, width: 600), scheme: scheme,
                        width: 600, to: outDir.appendingPathComponent("treediff-narrow-\(suffix).png")) && ok
            ok = render(VStack(spacing: 0) {
                            DemoCanvas(scheme: scheme, changes: messy, options: noMatch, width: 600)
                            DemoCanvas(scheme: scheme, changes: tidyLibrary, options: tidyOnly, width: 600)
                        }, scheme: scheme,
                        width: 600, to: outDir.appendingPathComponent("treediff-empty-\(suffix).png")) && ok
        }

        exit(ok ? 0 : 1)
    }

    @MainActor
    static func renderLive<V: View>(_ view: V, scheme: ColorScheme, size: CGSize, to url: URL) -> Bool {
        let hosting = NSHostingView(rootView: view)
        hosting.frame = CGRect(origin: .zero, size: size)
        let window = NSWindow(contentRect: hosting.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.appearance = NSAppearance(named: scheme == .dark ? .darkAqua : .aqua)
        window.isReleasedWhenClosed = false
        window.contentView = hosting
        hosting.layoutSubtreeIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.6))
        hosting.layoutSubtreeIfNeeded()
        guard let rep = hosting.bitmapImageRepForCachingDisplay(in: hosting.bounds) else { return false }
        hosting.cacheDisplay(in: hosting.bounds, to: rep)
        window.close()
        guard let data = rep.representation(using: .png, properties: [:]) else { return false }
        do {
            try data.write(to: url)
            print("Wrote \(url.path) (\(rep.pixelsWide)x\(rep.pixelsHigh), live)")
            return true
        } catch {
            FileHandle.standardError.write("Could not write \(url.path): \(error)\n".data(using: .utf8)!)
            return false
        }
    }

    @MainActor
    static func render<V: View>(_ view: V, scheme: ColorScheme, width: CGFloat = 900, to url: URL) -> Bool {
        NSApp.appearance = NSAppearance(named: scheme == .dark ? .darkAqua : .aqua)
        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        renderer.proposedSize = ProposedViewSize(width: width, height: nil)
        guard let image = renderer.cgImage else {
            FileHandle.standardError.write("Could not render \(url.lastPathComponent)\n".data(using: .utf8)!)
            return false
        }
        let rep = NSBitmapImageRep(cgImage: image)
        guard let data = rep.representation(using: .png, properties: [:]) else { return false }
        do {
            try data.write(to: url)
            print("Wrote \(url.path) (\(image.width)x\(image.height))")
            return true
        } catch {
            FileHandle.standardError.write("Could not write \(url.path): \(error)\n".data(using: .utf8)!)
            return false
        }
    }
}
