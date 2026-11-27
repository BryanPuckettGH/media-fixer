// swift-tools-version: 6.0
//
// PosterWall: an adaptive, Plex/Infuse-style poster grid for Plex Fixer.
//
// Build outside the project and any cloud-synced folder, for example:
//   swift build --package-path MacApp/Packages/PosterWall --scratch-path <scratch>/build-PosterWall
// Render the light/dark previews:
//   swift run --package-path MacApp/Packages/PosterWall --scratch-path <scratch>/build-PosterWall \
//       PosterWallDemo <output folder>
import PackageDescription

let package = Package(
    name: "PosterWall",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "PosterWall", targets: ["PosterWall"]),
        .executable(name: "PosterWallDemo", targets: ["PosterWallDemo"]),
    ],
    targets: [
        .target(name: "PosterWall"),
        .executableTarget(name: "PosterWallDemo", dependencies: ["PosterWall"]),
    ],
    swiftLanguageModes: [.v5]
)
