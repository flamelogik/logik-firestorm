import AppKit
import SwiftTerm

/// A terminal beside the dashboard, running the user's AI assistant: Claude Code,
/// Codex CLI, Gemini CLI or a command of their own, in a folder of their choosing.
/// It is the real command-line tool, so its permission prompts, slash commands and
/// sessions all work as they do in Terminal.
@MainActor
final class AssistantPane: NSObject, LocalProcessTerminalViewDelegate {
    static let shared = AssistantPane()

    let view = LocalProcessTerminalView(frame: NSRect(x: 0, y: 0, width: 640, height: 800))
    private var running = false

    /// The assistants offered in the menu: a name and the command it runs.
    static let presets: [(name: String, command: String)] = [
        ("Claude Code", "claude"),
        ("Codex CLI", "codex"),
        ("Gemini CLI", "gemini"),
    ]

    /// The folder the assistant starts in. An assistant registered for one folder only
    /// (Claude Code's --scope local, for instance) finds Logik Firestorm's tools there.
    static var folder: String {
        get { UserDefaults.standard.string(forKey: "assistantFolder") ?? NSHomeDirectory() }
        set { UserDefaults.standard.set(newValue, forKey: "assistantFolder") }
    }

    /// The command the pane runs, "" for none. FIRESTORM_ASSISTANT_CMD overrides the
    /// choice in the menu, which is also how the pane is tested without an assistant.
    static var command: String {
        get {
            ProcessInfo.processInfo.environment["FIRESTORM_ASSISTANT_CMD"]
                ?? UserDefaults.standard.string(forKey: "assistantCommand") ?? "claude"
        }
        set { UserDefaults.standard.set(newValue, forKey: "assistantCommand") }
    }

    static var commandName: String {
        if command.isEmpty { return "None" }
        return presets.first { $0.command == command }?.name ?? command
    }

    /// The shell line that starts `command`, or explains why it can't.
    private static var launchLine: String {
        let cmd = command.trimmingCharacters(in: .whitespaces)
        if cmd.isEmpty {
            return "echo 'No assistant is chosen. Pick one under Assistant in the Logik Firestorm menu.'"
        }
        let tool = String(cmd.split(separator: " ").first ?? "")
        let quotedTool = tool.replacingOccurrences(of: "'", with: "'\\''")
        // Claude Code installs into ~/.local/bin, which a login shell may not have on PATH
        return """
        PATH="$PATH:$HOME/.local/bin"; \
        if command -v '\(quotedTool)' >/dev/null 2>&1; then exec \(cmd); \
        else echo "'\(quotedTool)' is not installed for $(id -un)."; \
        echo "Install it, or pick another assistant under Assistant in the Logik Firestorm menu."; fi
        """
    }

    static var hidden: Bool {
        get { UserDefaults.standard.bool(forKey: "assistantHidden") }
        set { UserDefaults.standard.set(newValue, forKey: "assistantHidden") }
    }

    override init() {
        super.init()
        view.processDelegate = self
        view.font = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)
        // The dashboard's own colours
        view.nativeBackgroundColor = NSColor(srgbRed: 0x14 / 255, green: 0x14 / 255, blue: 0x14 / 255, alpha: 1)
        view.nativeForegroundColor = NSColor(srgbRed: 0xdd / 255, green: 0xdd / 255, blue: 0xdd / 255, alpha: 1)
        view.isHidden = Self.hidden
    }

    /// Start the assistant if it isn't running. Called when the pane is first shown, so merely
    /// launching the app starts nothing.
    func startIfNeeded() {
        guard !running, !view.isHidden else { return }
        running = true
        let shell = ProcessInfo.processInfo.environment["SHELL"] ?? "/bin/zsh"
        let folder = Self.folder.replacingOccurrences(of: "'", with: "'\\''")
        // A login shell, so PATH and the rest match what Terminal would give the assistant
        view.startProcess(executable: shell, args: ["-l", "-c", "cd '\(folder)' && \(Self.launchLine)"])
    }

    @objc func restart(_ sender: Any?) {
        if running { view.terminate() }
        running = false
        view.feed(text: "\u{1b}c")          // reset the screen
        startIfNeeded()
    }

    /// After the assistant or its folder changes: start over if it was running.
    func restartIfRunning() {
        if running { restart(nil) }
    }

    @objc func toggle(_ sender: Any?) {
        Self.hidden.toggle()
        view.isHidden = Self.hidden
        if !view.isHidden {
            startIfNeeded()
            view.window?.makeFirstResponder(view)
        }
    }

    // MARK: LocalProcessTerminalViewDelegate

    nonisolated func sizeChanged(source: LocalProcessTerminalView, newCols: Int, newRows: Int) {}
    nonisolated func setTerminalTitle(source: LocalProcessTerminalView, title: String) {}
    nonisolated func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}

    nonisolated func processTerminated(source: TerminalView, exitCode: Int32?) {
        Task { @MainActor in
            self.running = false
            self.view.feed(text: "\r\n\u{1b}[2m[The assistant has exited. View > Restart Assistant starts it again.]\u{1b}[0m\r\n")
        }
    }
}
