import AppKit
import ImageIO
import PosterWall
import SwiftUI

/// 18 sample titles: the 8 Harry Potter films (a collection section), the Dark Knight trilogy and
/// a mixed shelf. Some get a generated poster.jpg, some have none, one points at a missing file.
@MainActor
enum SampleLibrary {
    private struct Art {
        let motif: ArtMotif
        let colors: [Color]
        let accent: Color
        let tagline: String
    }

    private enum Poster {
        case art(Art)
        case none
        case missingFile
    }

    private struct Entry {
        let id: String
        let title: String
        let year: Int
        let badges: [PosterBadge]
        let poster: Poster
        var subtitle: String? = nil
        var kind: PosterItem.Kind = .movie
    }

    private static func rgb(_ r: Double, _ g: Double, _ b: Double) -> Color { Color(red: r, green: g, blue: b) }

    private static let harryPotter: [Entry] = [
        Entry(id: "hp-1", title: "Harry Potter and the Philosopher's Stone", year: 2001,
              badges: [.fourK, .hdr, .newName],
              poster: .art(Art(motif: .moonCastle, colors: [rgb(0.08, 0.1, 0.32), rgb(0.25, 0.14, 0.42)], accent: rgb(1, 0.86, 0.55), tagline: "Year one"))),
        Entry(id: "hp-2", title: "Harry Potter and the Chamber of Secrets", year: 2002,
              badges: [PosterBadge("1080p"), PosterBadge("DUPLICATE")],
              poster: .art(Art(motif: .vortex, colors: [rgb(0.04, 0.2, 0.14), rgb(0.02, 0.07, 0.05)], accent: rgb(0.45, 0.95, 0.6), tagline: "Year two"))),
        Entry(id: "hp-3", title: "Harry Potter and the Prisoner of Azkaban", year: 2004,
              badges: [.fourK, .hdr], poster: .none),
        Entry(id: "hp-4", title: "Harry Potter and the Goblet of Fire", year: 2005,
              badges: [PosterBadge("1080p")],
              poster: .art(Art(motif: .rings, colors: [rgb(0.32, 0.06, 0.04), rgb(0.08, 0.02, 0.03)], accent: rgb(0.45, 0.75, 1), tagline: "Year four"))),
        Entry(id: "hp-5", title: "Harry Potter and the Order of the Phoenix", year: 2007,
              badges: [.fourK, .dolbyVision], poster: .missingFile),
        Entry(id: "hp-6", title: "Harry Potter and the Half-Blood Prince", year: 2009,
              badges: [PosterBadge("720p"), PosterBadge("DUPLICATE")],
              poster: .art(Art(motif: .moonCastle, colors: [rgb(0.1, 0.16, 0.14), rgb(0.03, 0.05, 0.05)], accent: rgb(0.7, 1, 0.82), tagline: "Year six"))),
        Entry(id: "hp-7", title: "Harry Potter and the Deathly Hallows – Part 1", year: 2010,
              badges: [.fourK, .hdr], poster: .none),
        Entry(id: "hp-8", title: "Harry Potter and the Deathly Hallows – Part 2", year: 2011,
              badges: [.fourK, .hdr, .newName],
              poster: .art(Art(motif: .sunHorizon, colors: [rgb(0.2, 0.05, 0.08), rgb(0.55, 0.16, 0.1)], accent: rgb(1, 0.75, 0.3), tagline: "It all ends"))),
    ]

    private static let darkKnight: [Entry] = [
        Entry(id: "dk-1", title: "Batman Begins", year: 2005, badges: [.fourK, .hdr],
              poster: .art(Art(motif: .skyline, colors: [rgb(0.12, 0.12, 0.16), rgb(0.35, 0.22, 0.12)], accent: rgb(1, 0.78, 0.35), tagline: "Fear begins"))),
        Entry(id: "dk-2", title: "The Dark Knight", year: 2008, badges: [.fourK, .hdr, .duplicate],
              poster: .art(Art(motif: .skyline, colors: [rgb(0.05, 0.08, 0.16), rgb(0.12, 0.2, 0.36)], accent: rgb(0.55, 0.8, 1), tagline: "Why so serious"))),
        Entry(id: "dk-3", title: "The Dark Knight Rises", year: 2012, badges: [PosterBadge("1080p"), .newName],
              poster: .none),
    ]

    private static let shelf: [Entry] = [
        Entry(id: "m-inception", title: "Inception", year: 2010, badges: [.fourK, .hdr],
              poster: .art(Art(motif: .vortex, colors: [rgb(0.1, 0.14, 0.2), rgb(0.02, 0.03, 0.06)], accent: rgb(0.7, 0.85, 1), tagline: "Your mind is the scene"))),
        Entry(id: "m-arrival", title: "Arrival", year: 2016, badges: [PosterBadge("1080p")], poster: .none),
        Entry(id: "m-br2049", title: "Blade Runner 2049", year: 2017, badges: [.fourK, .hdr, PosterBadge("ATMOS")],
              poster: .art(Art(motif: .neonGrid, colors: [rgb(0.06, 0.02, 0.12), rgb(0.35, 0.07, 0.3)], accent: rgb(1, 0.35, 0.75), tagline: "The key to the future"))),
        Entry(id: "m-1917", title: "1917", year: 2019, badges: [.fourK, .duplicate], poster: .none),
        Entry(id: "m-spirited", title: "Spirited Away", year: 2001, badges: [PosterBadge("1080p"), .newName],
              poster: .art(Art(motif: .dunes, colors: [rgb(0.45, 0.72, 0.86), rgb(0.95, 0.75, 0.55)], accent: rgb(1, 0.95, 0.8), tagline: "A world of spirits"))),
        Entry(id: "m-eeaao", title: "Everything Everywhere All at Once", year: 2022,
              badges: [PosterBadge("720p"), PosterBadge("SAMPLE")], poster: .none),
        Entry(id: "tv-severance", title: "Severance", year: 2022, badges: [.fourK, .newName],
              poster: .none, subtitle: "TV show · 2 seasons", kind: .show),
        Entry(id: "m-strangelove", title: "Dr. Strangelove or: How I Learned to Stop Worrying and Love the Bomb",
              year: 1964, badges: [PosterBadge("1080p"), PosterBadge("REVIEW")], poster: .none),
    ]

    struct Library {
        let sections: [PosterSection]
        let posterFiles: [URL]
    }

    /// Writes the generated posters into `folder` (one sub-folder per title, like a real library)
    /// and returns the wall's sections.
    static func make(in folder: URL) -> Library {
        var files: [URL] = []
        func items(_ entries: [Entry]) -> [PosterItem] {
            entries.map { entry in
                let titleFolder = folder.appendingPathComponent("\(entry.title) (\(entry.year))", isDirectory: true)
                var posterFile: URL?
                switch entry.poster {
                case .art(let art):
                    let url = titleFolder.appendingPathComponent("poster.jpg")
                    if writePoster(art, title: entry.title, to: url) {
                        posterFile = url
                        files.append(url)
                    }
                case .missingFile:
                    posterFile = titleFolder.appendingPathComponent("poster.jpg") // never written
                case .none:
                    posterFile = nil
                }
                return PosterItem(id: entry.id, title: entry.title, year: entry.year, posterFile: posterFile,
                                  badges: entry.badges, subtitle: entry.subtitle, kind: entry.kind)
            }
        }
        let sections = [
            PosterSection(title: "Harry Potter", subtitle: "Collection · will be grouped in “Harry Potter/”",
                          systemImage: "rectangle.stack.fill", items: items(harryPotter)),
            PosterSection(title: "The Dark Knight", subtitle: "Collection", systemImage: "rectangle.stack.fill",
                          items: items(darkKnight)),
            PosterSection(id: "everything-else", title: "Everything Else", subtitle: "Stays where it is",
                          systemImage: "film.stack", items: items(shelf)),
        ]
        return Library(sections: sections, posterFiles: files)
    }

    private static func writePoster(_ art: Art, title: String, to url: URL) -> Bool {
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let renderer = ImageRenderer(content: DemoPosterArt(title: title, tagline: art.tagline, motif: art.motif,
                                                            colors: art.colors, accent: art.accent))
        renderer.scale = 2
        guard let image = renderer.cgImage,
              let destination = CGImageDestinationCreateWithURL(url as CFURL, "public.jpeg" as CFString, 1, nil)
        else { return false }
        CGImageDestinationAddImage(destination, image, [kCGImageDestinationLossyCompressionQuality: 0.86] as CFDictionary)
        return CGImageDestinationFinalize(destination)
    }
}
