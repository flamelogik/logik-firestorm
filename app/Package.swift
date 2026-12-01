// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "LogikFirestorm",
    platforms: [.macOS(.v14)],
    dependencies: [
        // Terminal emulator for the assistant pane
        .package(url: "https://github.com/migueldeicaza/SwiftTerm.git", from: "1.2.0")
    ],
    targets: [
        .executableTarget(
            name: "LogikFirestorm",
            dependencies: [.product(name: "SwiftTerm", package: "SwiftTerm")],
            path: "Sources/LogikFirestorm"
        )
    ]
)
