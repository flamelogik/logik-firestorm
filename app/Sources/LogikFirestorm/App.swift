import AppKit
import SwiftUI

/// A menu bar-only app shows nothing when opened from Finder, which reads as "nothing happened".
/// So opening it by hand brings up the dashboard; starting as a login item stays quiet.
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        let event = NSAppleEventManager.shared().currentAppleEvent
        let atLogin = event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
        let scripted = CommandLine.arguments.contains { $0.hasPrefix("--") }
        if !atLogin && !scripted {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { WebWindows.shared.show(.dashboard) }
        }
    }

    /// Opening the app again while it is running (a second double-click) does the same.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        WebWindows.shared.show(.dashboard)
        return false
    }
}

@main
struct LogikFirestormApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = BridgeModel.shared

    init() {
        // `LogikFirestorm --check` prints the bridge state and exits (non-zero unless connected).
        if CommandLine.arguments.contains("--check") { CLI.check() }
        // `LogikFirestorm --install-bridge` copies the app's bridge files into the hooks folder and exits.
        if CommandLine.arguments.contains("--install-bridge") { CLI.installBridge() }
        BridgeModel.shared.start()
        // `open -a "Logik Firestorm" --args --dashboard` opens that window at launch.
        for (flag, page) in [("--dashboard", WebPage.dashboard), ("--docs", .docs)]
        where CommandLine.arguments.contains(flag) {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { WebWindows.shared.show(page) }
        }
        // `--screenshots <dir>` writes menu.png, dashboard.png and docs.png, then exits.
        if let i = CommandLine.arguments.firstIndex(of: "--screenshots"), i + 1 < CommandLine.arguments.count {
            let dir = CommandLine.arguments[i + 1]
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { Screenshots.capture(to: dir) }
        }
    }

    var body: some Scene {
        MenuBarExtra {
            MenuView().environmentObject(model)
        } label: {
            Image(nsImage: StatusIcon.image(for: model.state, readOnly: model.readOnly))
        }
        .menuBarExtraStyle(.window)
    }
}

enum CLI {
    static func check() -> Never {
        let done = DispatchSemaphore(value: 0)
        var state = BridgeState.checking
        var running: String?
        Task.detached {
            (state, running) = await BridgeClient.check(preferredPort: nil) { _ in }
            done.signal()
        }
        done.wait()
        let files = BridgeFiles.status()
        print("\(files.summary)\n  folder  \(BridgeFiles.installDir.path)")
        if BridgeFiles.restartNeeded(running: running) {
            print("  Flame is running a different bridge from the installed one. Restart Flame to load it.")
        }
        print(state.headline)
        switch state {
        case .ready(let port, let project, let version):
            print("  project \(project)\n  flame   \(version)\n  port    \(port)")
            exit(0)
        default:
            if let port = state.port { print("  port    \(port)") }
            if let hint = state.hint { print("  \(hint)") }
            exit(1)
        }
    }
}

extension CLI {
    static func installBridge() -> Never {
        do {
            try BridgeFiles.install()
            print("Installed the bridge into \(BridgeFiles.installDir.path)")
            exit(0)
        } catch {
            print("Could not install the bridge: \(error.localizedDescription)")
            exit(1)
        }
    }
}

/// Renders the app's own views to PNG without the screen-recording permission
/// that capturing real windows would need.
@MainActor
enum Screenshots {
    static func capture(to dir: String) {
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)

        let menu = NSHostingView(rootView: MenuView().environmentObject(BridgeModel.shared)
            .background(Color(nsColor: .windowBackgroundColor)))
        menu.frame = NSRect(origin: .zero, size: menu.fittingSize)
        let holder = NSWindow(contentRect: menu.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        holder.contentView = menu
        holder.orderFrontRegardless()
        if let rep = menu.bitmapImageRepForCachingDisplay(in: menu.bounds) {
            menu.cacheDisplay(in: menu.bounds, to: rep)
            write(rep.representation(using: .png, properties: [:]), "\(dir)/menu.png")
        }

        WebWindows.shared.show(.dashboard)
        WebWindows.shared.show(.docs)
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) {
            let pages: [WebPage] = [.dashboard, .docs]
            var left = pages.count
            for page in pages {
                guard let view = WebWindows.shared.webView(for: page) else { left -= 1; continue }
                if page == .dashboard {
                    // The assistant pane, drawn by the terminal view itself
                    let pane = AssistantPane.shared.view
                    print("layout: window \(view.window?.frame.size ?? .zero) dashboard \(view.frame) assistant \(pane.frame)")
                    if CommandLine.arguments.contains("--drag-divider") { dragDivider(by: -300) }
                    if !pane.isHidden, let rep = pane.bitmapImageRepForCachingDisplay(in: pane.bounds) {
                        pane.cacheDisplay(in: pane.bounds, to: rep)
                        write(rep.representation(using: .png, properties: [:]), "\(dir)/assistant.png")
                    }
                }
                view.takeSnapshot(with: nil) { image, _ in
                    if let tiff = image?.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff) {
                        write(rep.representation(using: .png, properties: [:]), "\(dir)/\(page.rawValue).png")
                    }
                    left -= 1
                    if left == 0 { exit(0) }
                }
            }
        }
    }

    /// Drag the divider with real mouse events sent to the window, to prove a person can.
    private static func dragDivider(by dx: CGFloat) {
        guard let split = WebWindows.shared.dashboardSplit, let window = split.window else { return }
        let pane = AssistantPane.shared.view
        let before = pane.frame.width
        let start = split.convert(NSPoint(x: pane.frame.minX - split.dividerThickness / 2, y: split.bounds.midY), to: nil)
        func event(_ type: NSEvent.EventType, _ x: CGFloat) -> NSEvent {
            NSEvent.mouseEvent(with: type, location: NSPoint(x: x, y: start.y), modifierFlags: [],
                               timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                               context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!
        }
        // The split view tracks the drag in its own event loop, so queue the rest first
        for step in stride(from: dx / 6, through: dx, by: dx / 6) {
            NSApp.postEvent(event(.leftMouseDragged, start.x + step), atStart: false)
        }
        NSApp.postEvent(event(.leftMouseUp, start.x + dx), atStart: false)
        window.sendEvent(event(.leftMouseDown, start.x))
        print("divider drag by \(dx): assistant width \(before) -> \(pane.frame.width)")
    }

    private static func write(_ data: Data?, _ path: String) {
        guard let data else { return }
        try? data.write(to: URL(fileURLWithPath: path))
        print(path)
    }
}
