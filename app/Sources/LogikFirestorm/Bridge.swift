import Foundation

/// What the app knows about the bridge running inside Flame.
enum BridgeState: Equatable {
    case checking
    case down                                   // no bridge on any port
    case noToken(port: Int)                     // bridge up, token file missing
    case unauthorized(port: Int)                // bridge up, token rejected
    case busy(port: Int)                        // bridge up, Flame's main thread not answering
    case ready(port: Int, project: String, version: String)

    var port: Int? {
        switch self {
        case .checking, .down: return nil
        case .noToken(let p), .unauthorized(let p), .busy(let p), .ready(let p, _, _): return p
        }
    }
}

enum BridgeError: Error { case unauthorized, failed(String) }

/// HTTP client for firestorm_bridge.py. Everything here is safe to call off the main thread.
enum BridgeClient {
    static let ports = 9876...9890
    /// The bridge's per-user folder, by its rule: $XDG_CONFIG_HOME/logik_firestorm, else
    /// ~/.config/logik_firestorm; ~/.logik_firestorm while only that exists (a bridge from
    /// before the move that hasn't been restarted).
    static var folder: String {
        let xdg = ProcessInfo.processInfo.environment["XDG_CONFIG_HOME"] ?? ""
        let base = xdg.hasPrefix("/") ? xdg : NSString(string: "~/.config").expandingTildeInPath
        let new = (base as NSString).appendingPathComponent("logik_firestorm")
        let old = NSString(string: "~/.logik_firestorm").expandingTildeInPath
        let fm = FileManager.default
        return !fm.fileExists(atPath: new) && fm.fileExists(atPath: old) ? old : new
    }
    static var tokenPath: String { (folder as NSString).appendingPathComponent("token") }
    /// The bridge's read-only switch: on while this file exists. Shared with the bridge and
    /// the dashboard, and set here directly, so it works while Flame is busy or closed.
    static var readOnlyPath: String { (folder as NSString).appendingPathComponent("read_only") }

    /// The bridge token: FIRESTORM_TOKEN if set (as for the MCP server), else the token file.
    static func token() -> String? {
        let text = ProcessInfo.processInfo.environment["FIRESTORM_TOKEN"]
            ?? (try? String(contentsOfFile: tokenPath, encoding: .utf8)) ?? ""
        let token = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return token.isEmpty ? nil : token
    }

    static func url(_ port: Int, _ path: String) -> URL { URL(string: "http://127.0.0.1:\(port)\(path)")! }

    enum Probe { case up(Int, build: String?), silent(Int), none }

    /// Look for the bridge, trying `preferred` first. A port that accepts the connection but
    /// never answers counts as `silent`: the bridge's thread only runs when Flame's main
    /// thread lets Python in, so a blocked Flame leaves even /status hanging.
    static func probe(preferred: Int?) async -> Probe {
        var silent: Int?
        for port in ([preferred].compactMap { $0 } + ports.filter { $0 != preferred }) {
            var request = URLRequest(url: url(port, "/status"))
            request.timeoutInterval = port == preferred ? 3 : 1.5
            do {
                let (data, _) = try await URLSession.shared.data(for: request)
                if let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                   json["bridge"] as? String == "firestorm_bridge" { return .up(port, build: json["build"] as? String) }
            } catch let error as URLError where error.code != .cannotConnectToHost {
                if silent == nil { silent = port }
            } catch {}
        }
        return silent.map { .silent($0) } ?? .none
    }

    /// Run one bridge action. The bridge itself gives up after 120 s if Flame's main thread is busy.
    /// Sent with "log": false, so this app's polling doesn't fill the dashboard's action log.
    static func execute(port: Int, token: String, action: String,
                        params: [String: Any] = [:]) async throws -> Any {
        var request = URLRequest(url: url(port, "/execute"))
        request.httpMethod = "POST"
        request.timeoutInterval = 130
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: ["action": action, "params": params, "log": false])
        let (data, response) = try await URLSession.shared.data(for: request)
        if (response as? HTTPURLResponse)?.statusCode == 401 { throw BridgeError.unauthorized }
        guard let json = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw BridgeError.failed("Unexpected reply from the bridge")
        }
        guard json["ok"] as? Bool == true, let result = json["result"] else {
            throw BridgeError.failed(json["error"] as? String ?? "Unknown bridge error")
        }
        return result
    }

    /// One full look at the bridge: its state, and the build id of the code Flame loaded
    /// ("" for a bridge too old to report one). `onSlow` fires if Flame hasn't answered
    /// after a few seconds.
    static func check(preferredPort: Int?,
                      onSlow: @escaping @Sendable (Int) -> Void) async -> (BridgeState, build: String?) {
        let port: Int, build: String
        switch await probe(preferred: preferredPort) {
        case .none: return (.down, nil)
        case .silent(let p): return (.busy(port: p), nil)
        case .up(let p, let b): port = p; build = b ?? ""
        }
        return (await state(port: port, onSlow: onSlow), build)
    }

    private static func state(port: Int, onSlow: @escaping @Sendable (Int) -> Void) async -> BridgeState {
        guard let token = token() else { return .noToken(port: port) }
        let slow = Task {
            try await Task.sleep(nanoseconds: 3_000_000_000)
            onSlow(port)
        }
        defer { slow.cancel() }
        do {
            let project = try await execute(port: port, token: token, action: "get_current_project") as? [String: Any]
            let version = try await execute(port: port, token: token, action: "get_version") as? [String: Any]
            return .ready(port: port, project: project?["name"] as? String ?? "?",
                          version: version?["version"] as? String ?? "?")
        } catch BridgeError.unauthorized {
            return .unauthorized(port: port)
        } catch BridgeError.failed {
            // Flame answered, but with an error (no project open, say): connected all the same
            return .ready(port: port, project: "unknown", version: "unknown")
        } catch {
            // Timed out or the bridge went away mid-call; the next check sorts out which.
            return .busy(port: port)
        }
    }
}

/// Polls the bridge and publishes its state to the UI.
@MainActor
final class BridgeModel: ObservableObject {
    static let shared = BridgeModel()

    @Published private(set) var state: BridgeState = .checking {
        didSet { if state != oldValue { WebWindows.shared.bridgeChanged() } }
    }
    /// Build id of the bridge code Flame has loaded; nil when no bridge answered.
    @Published private(set) var runningBuild: String?
    @Published private(set) var files: BridgeFiles.Status = .noBundle
    /// Flame keeps the bridge it loaded at startup, so new files on disk need a restart.
    @Published private(set) var restartNeeded = false
    /// Why the last install from the menu failed, if it did.
    @Published private(set) var installError: String?
    @Published private(set) var readOnly = FileManager.default.fileExists(atPath: BridgeClient.readOnlyPath)
    @Published private(set) var readOnlyError: String?
    private var checking = false
    private var timer: Timer?
    private var ticks = 0

    func start() {
        refresh()
        refreshFiles()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { _ in
            Task { @MainActor in
                let model = BridgeModel.shared
                model.refresh()
                model.ticks += 1
                if model.ticks % 12 == 0 { model.refreshFiles() }   // the hooks folder is on a network share
            }
        }
    }

    /// Compare the app's bridge files with the installed ones, off the main thread.
    func refreshFiles() {
        let running = runningBuild
        Task.detached {
            let status = BridgeFiles.status(), restart = BridgeFiles.restartNeeded(running: running)
            await MainActor.run {
                BridgeModel.shared.files = status
                BridgeModel.shared.restartNeeded = restart
            }
        }
    }

    /// Copy the app's bridge files into the hooks folder. No confirmation dialog: the menu
    /// shows the result in place, which a dialog opened from a menu bar panel cannot be
    /// relied on to do.
    func installBridge() {
        installError = nil
        Task.detached {
            var failure: String?
            do { try BridgeFiles.install() } catch { failure = error.localizedDescription }
            let message = failure
            await MainActor.run {
                BridgeModel.shared.installError = message
                BridgeModel.shared.refreshFiles()
            }
        }
    }

    func setReadOnly(_ on: Bool) {
        let path = BridgeClient.readOnlyPath
        do {
            if on {
                try FileManager.default.createDirectory(atPath: (path as NSString).deletingLastPathComponent,
                                                        withIntermediateDirectories: true,
                                                        attributes: [.posixPermissions: 0o700])
                try "Firestorm bridge is read-only while this file exists.\n"
                    .write(toFile: path, atomically: true, encoding: .utf8)
            } else if FileManager.default.fileExists(atPath: path) {
                try FileManager.default.removeItem(atPath: path)
            }
            readOnlyError = nil
        } catch {
            readOnlyError = error.localizedDescription
        }
        readOnly = FileManager.default.fileExists(atPath: path)
    }

    /// One check at a time: a call waiting on a busy Flame must not be joined by more.
    func refresh() {
        // The dashboard can change it too
        let ro = FileManager.default.fileExists(atPath: BridgeClient.readOnlyPath)
        if ro != readOnly { readOnly = ro }
        guard !checking else { return }
        checking = true
        let preferred = state.port
        Task {
            let result = await BridgeClient.check(preferredPort: preferred) { port in
                Task { @MainActor in
                    if BridgeModel.shared.checking { BridgeModel.shared.state = .busy(port: port) }
                }
            }
            self.state = result.0
            if self.runningBuild != result.build {
                self.runningBuild = result.build
                self.refreshFiles()
            }
            self.checking = false
        }
    }
}
