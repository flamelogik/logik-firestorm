import AppKit
import SwiftUI

extension BridgeState {
    var colour: NSColor {
        switch self {
        case .ready: return .systemGreen
        case .busy, .noToken, .unauthorized: return .systemOrange
        case .checking, .down: return .systemGray
        }
    }

    var headline: String {
        switch self {
        case .checking: return "Checking…"
        case .down: return "Bridge not running"
        case .noToken: return "Bridge running, no token"
        case .unauthorized: return "Bridge running, token rejected"
        case .busy: return "Flame isn't answering"
        case .ready: return "Connected to Flame"
        }
    }

    /// What to do about it, when there is something to do.
    var hint: String? {
        switch self {
        case .down:
            return "Start Flame and load a project, or use Logik Firestorm > Start Bridge in Flame's main menu."
        case .noToken:
            return "No token at \(BridgeClient.tokenPath). The bridge writes it when it starts; Flame may be running as another user."
        case .unauthorized:
            return "The bridge rejected the token in \(BridgeClient.tokenPath). Flame may be running as another user."
        case .busy:
            return "The bridge is there, but it can only answer while Flame is idle. Flame may be rendering, showing a dialog, or waiting for a key to be released. Click into Flame."
        case .checking, .ready:
            return nil
        }
    }
}

struct MenuView: View {
    @EnvironmentObject var model: BridgeModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Circle().fill(Color(nsColor: model.state.colour)).frame(width: 9, height: 9)
                Text(model.state.headline).font(.headline)
                Spacer()
            }

            if case .ready(let port, let project, let version) = model.state {
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 4) {
                    row("Project", project)
                    row("Flame", version)
                    row("Port", String(port))
                }
            } else if let port = model.state.port {
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 4) { row("Port", String(port)) }
            }

            if let hint = model.state.hint {
                Text(hint).font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text("Read-only").font(.callout)
                    Spacer()
                    Toggle("Read-only", isOn: Binding(get: { model.readOnly }, set: { model.setReadOnly($0) }))
                        .labelsHidden().toggleStyle(.switch).controlSize(.small)
                }
                Text(model.readOnly
                     ? "Your assistant and the dashboard can look but not change anything in Flame."
                     : "Your assistant can change the open project. Turn on to allow reads only.")
                    .font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                if let error = model.readOnlyError {
                    Text("Could not change it: \(error)").font(.caption).foregroundStyle(.red)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            Divider()

            AssistantSettings()

            Divider()

            let up = model.state.port != nil
            Button("Open Dashboard") { WebWindows.shared.show(.dashboard) }.disabled(!up)
            Button("Tools Reference") { WebWindows.shared.show(.docs) }.disabled(!up)
            Button("Open Dashboard in Browser") { WebWindows.openInBrowser() }.disabled(!up)

            Divider()

            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(model.files.summary).font(.callout)
                    Spacer()
                    if let action = model.files.action { Button(action) { model.installBridge() } }
                }
                if let error = model.installError {
                    Text("Could not install: \(error)").font(.callout).foregroundStyle(.red)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if model.restartNeeded {
                    Text("Flame is running a different bridge from the installed one. Restart Flame to load it.")
                        .font(.callout).foregroundStyle(.orange)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Text(BridgeFiles.hooksFolder).font(.caption).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.head)
                    Spacer()
                    Button("Change…") { Installer.chooseFolder() }.font(.caption)
                }
            }

            Divider()

            HStack {
                Button("Refresh") { model.refresh(); model.refreshFiles() }
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }
            }
        }
        .buttonStyle(.link)
        .padding(14)
        .frame(width: 320)
        .onAppear { model.refreshFiles() }
    }

    private func row(_ label: String, _ value: String) -> some View {
        GridRow {
            Text(label).foregroundStyle(.secondary)
            Text(value).textSelection(.enabled).lineLimit(1).truncationMode(.middle)
        }
        .font(.callout)
    }
}

enum StatusIcon {
    /// Coloured (non-template) menu bar symbol so state reads at a glance.
    /// A link, not a flame: FlameMonitor already puts a coloured flame in the menu bar.
    /// A lock instead of the link while read-only is on.
    static func image(for state: BridgeState, readOnly: Bool = false) -> NSImage {
        let config = NSImage.SymbolConfiguration(pointSize: 14, weight: .bold)
            .applying(.init(paletteColors: [state.colour]))
        let img = NSImage(systemSymbolName: readOnly ? "lock.fill" : "link",
                          accessibilityDescription: readOnly ? "Firestorm bridge status, read-only" : "Firestorm bridge status")?
            .withSymbolConfiguration(config) ?? NSImage()
        img.isTemplate = false
        return img
    }
}

/// Which assistant the dashboard window's pane runs, and in which folder.
struct AssistantSettings: View {
    @State private var command = AssistantPane.command
    @State private var folder = AssistantPane.folder
    @State private var connecting = false
    @State private var connectResult: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Assistant").font(.callout)
                Spacer()
                Picker("Assistant", selection: Binding(get: { command }, set: { choose($0) })) {
                    ForEach(AssistantPane.presets, id: \.command) { Text($0.name).tag($0.command) }
                    if !command.isEmpty && !AssistantPane.presets.contains(where: { $0.command == command }) {
                        Text(command).tag(command)
                    }
                    Text("None").tag("")
                }
                .labelsHidden().controlSize(.small).fixedSize()
            }
            HStack {
                Text(folder).font(.caption).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.head)
                Spacer()
                Button("Change…") { chooseFolder() }.font(.caption)
            }
            HStack {
                Menu(connecting ? "Connecting…" : "Connect tools to…") {
                    ForEach(Connector.clients, id: \.id) { client in
                        Button(client.name) { connect(client.id) }
                    }
                }
                .menuStyle(.borderlessButton).fixedSize().disabled(connecting).font(.callout)
                Spacer()
            }
            if let result = connectResult {
                Text(result).font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
        .onAppear { command = AssistantPane.command; folder = AssistantPane.folder }
    }

    private func connect(_ client: String) {
        connecting = true
        connectResult = nil
        Task.detached {
            let result = Connector.run(client)
            await MainActor.run { connecting = false; connectResult = result }
        }
    }

    private func choose(_ new: String) {
        command = new
        AssistantPane.command = new
        AssistantPane.shared.restartIfRunning()
    }

    private func chooseFolder() {
        if let key = NSApp.keyWindow, key.className.contains("MenuBarExtra") { key.close() }
        let panel = NSOpenPanel()
        panel.title = "Assistant Folder"
        panel.message = "Choose the folder the assistant starts in."
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.directoryURL = URL(fileURLWithPath: AssistantPane.folder)
        NSApp.activate(ignoringOtherApps: true)
        if panel.runModal() == .OK, let url = panel.url {
            AssistantPane.folder = url.path
            folder = url.path
            AssistantPane.shared.restartIfRunning()
        }
    }
}

/// Registers Logik Firestorm's MCP server with an assistant, through the
/// logik-firestorm command: a local install if there is one, else uvx.
enum Connector {
    static let clients: [(id: String, name: String)] = [
        ("claude-code", "Claude Code"), ("claude-desktop", "Claude Desktop"), ("cursor", "Cursor"),
        ("vscode", "VS Code"), ("codex", "Codex CLI"), ("gemini", "Gemini CLI"),
    ]
    /// Where uvx fetches the server from (not on PyPI yet). Used only when the
    /// logik-firestorm command isn't installed (setup_mcp_client.sh, or uv tool install).
    static let source = "git+https://github.com/flamelogik/logik-firestorm"

    static func run(_ client: String) -> String {
        let script = """
        PATH="$PATH:$HOME/.local/bin"
        VENV="${XDG_CONFIG_HOME:-$HOME/.config}/logik_firestorm/venv"
        [ -x "$VENV/bin/logik-firestorm" ] || VENV="$HOME/.logik_firestorm/venv"
        if [ -x "$VENV/bin/logik-firestorm" ]; then
            exec "$VENV/bin/logik-firestorm" connect --client \(client)
        elif command -v logik-firestorm >/dev/null 2>&1; then
            exec logik-firestorm connect --client \(client)
        elif command -v uvx >/dev/null 2>&1; then
            FIRESTORM_SOURCE='\(source)' exec uvx --from '\(source)' logik-firestorm connect --client \(client)
        else
            echo "Needs uv (https://docs.astral.sh/uv/): curl -LsSf https://astral.sh/uv/install.sh | sh"
            exit 1
        fi
        """
        let process = Process()
        process.executableURL = URL(fileURLWithPath: ProcessInfo.processInfo.environment["SHELL"] ?? "/bin/zsh")
        process.arguments = ["-l", "-c", script]
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        do { try process.run() } catch { return "Could not run: \(error.localizedDescription)" }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        let lines = String(decoding: data, as: UTF8.self).split(separator: "\n").map(String.init)
            .filter { $0.hasPrefix("==>") || $0.contains("Needs uv") || $0.contains("not registered") }
        return lines.isEmpty ? (process.terminationStatus == 0 ? "Done." : "Failed.") : lines.joined(separator: "\n")
    }
}

/// Picking the hooks folder from the menu.
@MainActor
enum Installer {
    static func chooseFolder() {
        dismissMenu()
        let panel = NSOpenPanel()
        panel.title = "Flame Python Hooks Folder"
        panel.message = "Choose the Python hooks folder Flame scans. The bridge goes in a logik_firestorm folder inside it."
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.directoryURL = URL(fileURLWithPath: BridgeFiles.hooksFolder)
        NSApp.activate(ignoringOtherApps: true)
        if panel.runModal() == .OK, let url = panel.url {
            BridgeFiles.hooksFolder = url.path
            BridgeModel.shared.refreshFiles()
        }
    }

    private static func dismissMenu() {
        if let key = NSApp.keyWindow, key.className.contains("MenuBarExtra") { key.close() }
    }
}
