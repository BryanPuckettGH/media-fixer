// swift-tools-version: 6.0
//
// TreeDiff: a Finder-like "before and after" tree for Plex Fixer.
// Build from outside any cloud-synced folder, for example:
//   swift build --package-path <this folder> --scratch-path <scratch>/build-TreeDiff
import PackageDescription

let package = Package(
    name: "TreeDiff",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "TreeDiff", targets: ["TreeDiff"]),
        .executable(name: "TreeDiffDemo", targets: ["TreeDiffDemo"]),
    ],
    targets: [
        .target(name: "TreeDiff"),
        .executableTarget(name: "TreeDiffDemo", dependencies: ["TreeDiff"]),
        .testTarget(name: "TreeDiffTests", dependencies: ["TreeDiff"]),
    ],
    swiftLanguageModes: [.v5]
)
