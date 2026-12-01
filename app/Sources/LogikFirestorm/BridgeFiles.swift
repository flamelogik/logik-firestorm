import CryptoKit
import Foundation

/// The bridge's own files: a copy ships inside the app (Resources/bridge, put there by
/// build.sh) and can be installed into a Flame Python hooks folder from the menu.
enum BridgeFiles {
    static let names = [
        "firestorm_hook.py", "firestorm_bridge.py", "firestorm_config.example.json",
        "web/dashboard.html", "web/dashboard.css", "web/dashboard.js",
        "web/docs.html", "web/docs.css", "web/docs.js",
    ]

    enum Status: Equatable {
        case noBundle                 // this build of the app carries no bridge files
        case hooksFolderMissing
        case notInstalled
        case upToDate
        case updateAvailable          // the app's copy is the newer one
        case installedIsNewer         // the installed copy has been changed since this app was built
    }

    static var bundled: URL? {
        guard let dir = Bundle.main.resourceURL?.appendingPathComponent("bridge"),
              FileManager.default.fileExists(atPath: dir.appendingPathComponent("firestorm_bridge.py").path)
        else { return nil }
        return dir
    }

    /// The hooks folder Flame scans. FIRESTORM_HOOKS_DIR overrides it, as for install_bridge.sh;
    /// then a folder chosen in the menu; then the one Flame's sysconfig names.
    static var hooksFolder: String {
        get {
            ProcessInfo.processInfo.environment["FIRESTORM_HOOKS_DIR"]
                ?? UserDefaults.standard.string(forKey: "hooksFolder")
                ?? detectedHooksFolder
        }
        set { UserDefaults.standard.set(newValue, forKey: "hooksFolder") }
    }

    /// The "python" folder of the shared folder named in /opt/Autodesk/cfg/sysconfig.cfg,
    /// following its link to a shared sysconfig.cfg, as Flame does; else Flame's default.
    static let detectedHooksFolder: String = {
        func find(_ obj: Any, _ key: String) -> Any? {
            guard let dict = obj as? [String: Any] else { return nil }
            if let v = dict[key] { return v }
            for v in dict.values { if let r = find(v, key) { return r } }
            return nil
        }
        var path: String? = "/opt/Autodesk/cfg/sysconfig.cfg"
        var seen = Set<String>()
        while let p = path, !seen.contains(p),
              let data = FileManager.default.contents(atPath: p),
              let cfg = try? JSONSerialization.jsonObject(with: data) {
            seen.insert(p)
            if let shared = (find(cfg, "shared_folders") as? [String: Any])?["default"] as? String, !shared.isEmpty {
                return (shared as NSString).appendingPathComponent("python")
            }
            path = (find(cfg, "versions") as? [String: Any])?.values.first as? String
        }
        return "/opt/Autodesk/shared/python"
    }()

    static var installDir: URL { URL(fileURLWithPath: hooksFolder).appendingPathComponent("logik_firestorm") }

    static func status() -> Status {
        guard let bundled else { return .noBundle }
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: hooksFolder, isDirectory: &isDir), isDir.boolValue else { return .hooksFolderMissing }
        guard fm.fileExists(atPath: installDir.appendingPathComponent("firestorm_bridge.py").path) else { return .notInstalled }

        var differs = false, appIsNewer = false
        for name in names {
            let ours = bundled.appendingPathComponent(name), theirs = installDir.appendingPathComponent(name)
            guard let a = try? Data(contentsOf: ours) else { continue }
            guard let b = try? Data(contentsOf: theirs) else { differs = true; appIsNewer = true; continue }
            if a != b {
                differs = true
                if modified(ours) > modified(theirs) { appIsNewer = true }
            }
        }
        return !differs ? .upToDate : appIsNewer ? .updateAvailable : .installedIsNewer
    }

    /// Copy the app's bridge files into the hooks folder, keeping their modification dates.
    static func install() throws {
        guard let bundled else { throw CocoaError(.fileNoSuchFile) }
        let fm = FileManager.default
        try fm.createDirectory(at: installDir.appendingPathComponent("web"), withIntermediateDirectories: true)
        for name in names {
            let target = installDir.appendingPathComponent(name)
            if fm.fileExists(atPath: target.path) { try fm.removeItem(at: target) }
            try fm.copyItem(at: bundled.appendingPathComponent(name), to: target)
        }
        // The pages used to live in web_ui.py
        try? fm.removeItem(at: installDir.appendingPathComponent("web_ui.py"))
        // Before the rename this was "Flame MCP", in a flame_mcp folder. Flame would load both.
        let old = URL(fileURLWithPath: hooksFolder).appendingPathComponent("flame_mcp")
        if fm.fileExists(atPath: old.appendingPathComponent("flame_mcp_hook.py").path) { try? fm.removeItem(at: old) }
    }

    /// Whether Flame must restart to be running the installed bridge. `running` is the build
    /// id from /status: nil when no bridge answered, "" from a bridge too old to report one.
    static func restartNeeded(running: String?) -> Bool {
        guard let running,
              let data = try? Data(contentsOf: installDir.appendingPathComponent("firestorm_bridge.py")) else { return false }
        if running.isEmpty {
            // An old bridge is running. That only differs from the installed file if the
            // installed one is new enough to report a build id.
            return String(decoding: data, as: UTF8.self).contains("BUILD_ID")
        }
        return running != String(SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined().prefix(12))
    }

    private static func modified(_ url: URL) -> Date {
        (try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
    }
}

extension BridgeFiles.Status {
    var summary: String {
        switch self {
        case .noBundle: return "This build of the app carries no bridge files"
        case .hooksFolderMissing: return "Hooks folder not found"
        case .notInstalled: return "Bridge not installed"
        case .upToDate: return "Bridge files up to date"
        case .updateAvailable: return "Bridge update available"
        case .installedIsNewer: return "Installed bridge is newer than this app's copy"
        }
    }

    /// The label for the install button, where installing makes sense.
    var action: String? {
        switch self {
        case .notInstalled: return "Install"
        case .updateAvailable: return "Update"
        case .installedIsNewer: return "Replace"
        case .noBundle, .hooksFolderMissing, .upToDate: return nil
        }
    }
}
