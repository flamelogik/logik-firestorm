import AppKit
import WebKit

enum WebPage: String {
    case dashboard, docs

    var title: String { self == .dashboard ? "Logik Firestorm" : "Logik Firestorm \u{2014} Tools Reference" }

    /// The dashboard takes the token from the URL fragment, which is never sent to a server.
    func url(port: Int) -> URL {
        switch self {
        case .dashboard:
            return URL(string: "http://127.0.0.1:\(port)/#token=\(BridgeClient.token() ?? "")")!
        case .docs:
            return URL(string: "http://127.0.0.1:\(port)/docs")!
        }
    }
}

/// The bridge's own pages, shown in app windows. Plain AppKit windows, because SwiftUI's
/// openWindow is unreliable from a menu bar-only (LSUIElement) app.
@MainActor
final class WebWindows: NSObject, WKUIDelegate, WKNavigationDelegate, NSSplitViewDelegate {
    static let shared = WebWindows()

    private var windows: [WebPage: NSWindow] = [:]
    private var views: [WebPage: WKWebView] = [:]
    private var loadedPort: [WebPage: Int] = [:]
    private(set) var dashboardSplit: NSSplitView?

    static let assistantDefaultWidth: CGFloat = 1200
    static let assistantMinWidth: CGFloat = 320
    static let dashboardMinWidth: CGFloat = 520

    func webView(for page: WebPage) -> WKWebView? { views[page] }

    func show(_ page: WebPage) {
        // Dismiss the menu bar dropdown so the new window isn't left behind it.
        if let key = NSApp.keyWindow, key.className.contains("MenuBarExtra") { key.close() }

        let window = windows[page] ?? make(page)
        windows[page] = window
        load(page)
        becomeRegular()
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        if page == .dashboard { AssistantPane.shared.startIfNeeded() }
    }

    static func openInBrowser() {
        guard let port = BridgeModel.shared.state.port else { return }
        NSWorkspace.shared.open(WebPage.dashboard.url(port: port))
    }

    /// Load the page, unless it is already showing for the bridge's current port.
    /// A page that has loaded is left alone when the bridge stops answering: the dashboard
    /// shows its own "Disconnected", and replacing it would lose what the user was looking at.
    private func load(_ page: WebPage, force: Bool = false) {
        guard let view = views[page] else { return }
        let state = BridgeModel.shared.state
        if case .ready(let port, _, _) = state {
            if force || loadedPort[page] != port {
                loadedPort[page] = port
                view.load(URLRequest(url: page.url(port: port)))
            }
        } else if force || loadedPort[page] == nil {
            loadedPort[page] = nil
            view.loadHTMLString("""
                <body style="font: 14px -apple-system; background:#141414; color:#bbb; padding:40px; max-width:560px">
                <h2 style="color:#e87000">\(state.headline)</h2>
                <p>\(state.hint ?? "Looking for the bridge…")</p>
                <p>This window loads by itself once Flame answers.</p></body>
                """, baseURL: nil)
        }
    }

    /// Called when the bridge's state changes: fill in any window still waiting for it.
    func bridgeChanged() {
        for page in views.keys where loadedPort[page] == nil { load(page) }
    }

    /// Reload the frontmost page (View > Reload).
    @objc func reloadFront(_ sender: Any?) {
        guard let page = windows.first(where: { $0.value.isKeyWindow })?.key else { return }
        load(page, force: true)
    }

    /// Show or hide the assistant pane, then rebuild the menu so its item reads the other way.
    @objc func toggleAssistant(_ sender: Any?) {
        AssistantPane.shared.toggle(sender)
        NSApp.mainMenu = makeMainMenu()
    }

    // MARK: Dock and Cmd-Tab presence

    /// While a window is open the app is a regular one, so it shows in the Dock, in Cmd-Tab
    /// and in Force Quit. With no window it goes back to living only in the menu bar.
    private func becomeRegular() {
        NSApp.setActivationPolicy(.regular)
        NSApp.mainMenu = makeMainMenu()
    }

    @objc private func windowClosed(_ note: Notification) {
        let closing = note.object as? NSWindow
        if !windows.values.contains(where: { $0 !== closing && $0.isVisible }) {
            NSApp.setActivationPolicy(.accessory)
        }
    }

    /// A regular app needs a main menu, or Cmd-Q, Cmd-W and copy/paste do nothing.
    private func makeMainMenu() -> NSMenu {
        func menu(_ title: String, _ items: [NSMenuItem]) -> NSMenuItem {
            let item = NSMenuItem(), sub = NSMenu(title: title)
            items.forEach(sub.addItem)
            item.submenu = sub
            return item
        }
        func item(_ title: String, _ action: Selector, _ key: String, target: AnyObject? = nil) -> NSMenuItem {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
            item.target = target
            return item
        }
        let main = NSMenu()
        main.addItem(menu("Logik Firestorm", [
            item("Hide Logik Firestorm", #selector(NSApplication.hide(_:)), "h"),
            .separator(),
            item("Quit Logik Firestorm", #selector(NSApplication.terminate(_:)), "q"),
        ]))
        main.addItem(menu("Edit", [
            item("Cut", #selector(NSText.cut(_:)), "x"),
            item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"),
            item("Select All", #selector(NSText.selectAll(_:)), "a"),
        ]))
        main.addItem(menu("View", [
            item("Reload Dashboard", #selector(reloadFront(_:)), "r", target: self),
            .separator(),
            item(AssistantPane.hidden ? "Show Assistant" : "Hide Assistant", #selector(toggleAssistant(_:)), "j", target: self),
            item("Restart Assistant", #selector(AssistantPane.restart(_:)), "R", target: AssistantPane.shared),
        ]))
        main.addItem(menu("Window", [
            item("Close", #selector(NSWindow.performClose(_:)), "w"),
            item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
        ]))
        return main
    }

    private func make(_ page: WebPage) -> NSWindow {
        let view = WKWebView(frame: .zero, configuration: WKWebViewConfiguration())
        view.uiDelegate = self
        view.navigationDelegate = self
        views[page] = view

        let size = page == .dashboard ? NSSize(width: 1680, height: 900) : NSSize(width: 980, height: 820)
        let window = NSWindow(contentRect: NSRect(origin: .zero, size: size),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        if page == .dashboard {
            // Dashboard on the left, the assistant on the right, with a divider to drag between them
            let split = PaneSplitView(frame: NSRect(origin: .zero, size: size))
            split.isVertical = true
            split.delegate = self
            split.addArrangedSubview(view)
            split.addArrangedSubview(AssistantPane.shared.view)
            split.setHoldingPriority(.defaultLow, forSubviewAt: 0)      // the dashboard takes up window resizes
            split.setHoldingPriority(.defaultHigh, forSubviewAt: 1)
            window.contentView = split
            dashboardSplit = split
        } else {
            window.contentView = view
        }
        window.contentMinSize = NSSize(width: 760, height: 480)
        window.title = page.title
        window.isReleasedWhenClosed = false
        window.setFrameAutosaveName("LogikFirestorm.\(page.rawValue)")
        if !window.setFrameUsingName("LogikFirestorm.\(page.rawValue)") { window.center() }
        if let split = dashboardSplit, page == .dashboard {
            // After the window has its real size: restore the divider, or give the assistant its default width
            split.layoutSubtreeIfNeeded()
            let key = "LogikFirestorm.split2"
            split.autosaveName = key
            if UserDefaults.standard.object(forKey: "NSSplitView Subview Frames \(key)") == nil {
                let width = split.bounds.width
                let pane = min(Self.assistantDefaultWidth, width - Self.dashboardMinWidth)
                split.setPosition(width - split.dividerThickness - max(pane, Self.assistantMinWidth), ofDividerAt: 0)
            }
        }
        NotificationCenter.default.addObserver(self, selector: #selector(windowClosed(_:)),
                                               name: NSWindow.willCloseNotification, object: window)
        return window
    }

    // MARK: WKNavigationDelegate

    /// Keep the windows on the bridge's own pages; anything else opens in the browser.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if url.scheme == "about" || url.host == "127.0.0.1" {
            decisionHandler(.allow)
        } else {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        }
    }

    // MARK: WKUIDelegate — without these, the dashboard's alert() and confirm() do nothing

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        present(alert, in: webView) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        present(alert, in: webView) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    private func present(_ alert: NSAlert, in webView: WKWebView,
                         then done: @escaping (NSApplication.ModalResponse) -> Void) {
        if let window = webView.window {
            alert.beginSheetModal(for: window, completionHandler: done)
        } else {
            done(alert.runModal())
        }
    }
}

// MARK: The divider between the dashboard and the assistant

extension WebWindows {
    func splitView(_ splitView: NSSplitView, constrainMinCoordinate proposed: CGFloat, ofSubviewAt index: Int) -> CGFloat {
        Self.dashboardMinWidth
    }

    func splitView(_ splitView: NSSplitView, constrainMaxCoordinate proposed: CGFloat, ofSubviewAt index: Int) -> CGFloat {
        splitView.bounds.width - splitView.dividerThickness - Self.assistantMinWidth
    }

    /// A wider grab area than the divider that is drawn.
    func splitView(_ splitView: NSSplitView, effectiveRect proposed: NSRect, forDrawnRect drawn: NSRect,
                   ofDividerAt index: Int) -> NSRect {
        drawn.insetBy(dx: -4, dy: 0)
    }
}

/// A split view with a divider wide enough to see and grab. The thin style's one-pixel
/// divider could not be dragged between a web view and a terminal view.
final class PaneSplitView: NSSplitView {
    override var dividerThickness: CGFloat { 7 }
    override var dividerColor: NSColor { NSColor(srgbRed: 0x2e / 255, green: 0x2e / 255, blue: 0x2e / 255, alpha: 1) }

    override func drawDivider(in rect: NSRect) {
        dividerColor.setFill()
        rect.fill()
        // A short grip in the middle, so it reads as draggable
        NSColor(white: 0.45, alpha: 1).setFill()
        NSRect(x: rect.midX - 1, y: rect.midY - 14, width: 2, height: 28).fill()
    }
}
