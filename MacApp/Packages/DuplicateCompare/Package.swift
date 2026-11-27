// swift-tools-version:5.10
// DuplicateCompare: a side-by-side comparison card (and a compact list row) for the
// copies of one movie or episode that Plex Fixer found. Pure SwiftUI, macOS 14+.
//
// Build from outside the project (and any cloud-synced folder) so .build never lands in the project, for example:
//   swift build --package-path <this folder> --scratch-path /tmp/build-DuplicateCompare
//   swift run   --package-path <this folder> --scratch-path /tmp/build-DuplicateCompare DuplicateCompareDemo [output-folder]
import PackageDescription

let package = Package(
    name: "DuplicateCompare",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "DuplicateCompare", targets: ["DuplicateCompare"]),
    ],
    targets: [
        .target(name: "DuplicateCompare"),
        .executableTarget(
            name: "DuplicateCompareDemo",
            dependencies: ["DuplicateCompare"]
        ),
        .testTarget(
            name: "DuplicateCompareTests",
            dependencies: ["DuplicateCompare"]
        ),
    ]
)
