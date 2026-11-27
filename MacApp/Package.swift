// swift-tools-version: 6.0
// Media Fixer for Mac: a SwiftUI front end for the Python engine in ../plexfixer.
//
// Build (keep .build out of the source folder):
//   swift build --package-path MacApp --scratch-path <SCRATCH>/build-app
//   swift test  --package-path MacApp --scratch-path <SCRATCH>/build-app
import PackageDescription

let package = Package(
    name: "MediaFixer",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "MediaFixer", targets: ["MediaFixer"]),
        .library(name: "PlexFixerKit", targets: ["PlexFixerKit"]),
    ],
    targets: [
        // Models (plan.json, tv-plan.json, events), engine runner, settings -> flags.
        .target(name: "PlexFixerKit", path: "Sources/PlexFixerKit"),
        // The SwiftUI app.
        .executableTarget(
            name: "MediaFixer",
            dependencies: ["PlexFixerKit"],
            path: "Sources/MediaFixer"
        ),
        .testTarget(
            name: "PlexFixerKitTests",
            dependencies: ["PlexFixerKit"],
            path: "Tests/PlexFixerKitTests"
        ),
    ],
    swiftLanguageModes: [.v5]
)
