import Foundation

/// Where the engine, python3, ffprobe and the data folder are.
public struct EnginePaths: Sendable, Equatable {
    public var engineDir: URL
    public var python: URL
    public var pythonVersion: String
    public var home: URL

    public init(engineDir: URL, python: URL, pythonVersion: String, home: URL) {
        self.engineDir = engineDir; self.python = python; self.pythonVersion = pythonVersion; self.home = home
    }
}

public enum LocatorError: Error, LocalizedError, Equatable {
    case engineNotFound
    case pythonNotFound(tried: [String])
    case pythonTooOld(path: String, version: String)

    public var errorDescription: String? {
        switch self {
        case .engineNotFound:
            return String(localized: "The Media Fixer engine could not be found. Please reinstall Media Fixer.")
        case .pythonNotFound:
            return String(localized: "Media Fixer needs Apple's free Command Line Tools (includes Python 3).")
        case .pythonTooOld(let path, let version):
            return String(localized: "The Python at \(path) is version \(version), but Media Fixer needs 3.9 or newer.")
        }
    }

    public var helpText: String {
        switch self {
        case .engineNotFound:
            return String(localized: "The engine folder (with plexfixer inside) is normally inside the app. You can also point to it with the PLEXFIXER_ENGINE_DIR setting.")
        case .pythonNotFound:
            return String(localized: "Press Install… and follow Apple's installer (a few minutes, free), then press Check Again. If you already have Python 3.9 or newer somewhere else, choose it in Settings › Checking Files.")
        case .pythonTooOld:
            return String(localized: "Press Install… to get Apple's free Command Line Tools (they include a newer Python), or install Python from python.org. Then press Check Again.")
        }
    }
}

public enum EngineLocator {
    public static let pythonCandidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
    public static let ffprobeCandidates = ["/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe"]

    static func hasEngine(_ dir: URL) -> Bool {
        var isDir: ObjCBool = false
        let pkg = dir.appendingPathComponent("plexfixer")
        return FileManager.default.fileExists(atPath: pkg.path, isDirectory: &isDir) && isDir.boolValue
            && FileManager.default.fileExists(atPath: pkg.appendingPathComponent("__main__.py").path)
    }

    /// Bundle.main.resourceURL/engine (if it has plexfixer/), else $PLEXFIXER_ENGINE_DIR, else (debug builds only) the repo found by walking up from the sources.
    public static func engineDirectory(bundle: Bundle = .main,
                                       environment: [String: String] = ProcessInfo.processInfo.environment) -> URL? {
        if let res = bundle.resourceURL?.appendingPathComponent("engine"), hasEngine(res) { return res }
        if let env = environment["PLEXFIXER_ENGINE_DIR"], !env.isEmpty {
            let url = URL(fileURLWithPath: (env as NSString).expandingTildeInPath)
            if hasEngine(url) { return url }
        }
        #if DEBUG
        // Development builds: walk up from this source file and the executable to find the repo's engine.
        var starts = [URL(fileURLWithPath: #filePath)]
        if let exe = Bundle.main.executableURL { starts.append(exe) }
        for start in starts {
            var dir = start.deletingLastPathComponent()
            for _ in 0..<8 {
                if hasEngine(dir) { return dir }
                dir = dir.deletingLastPathComponent()
            }
        }
        #endif
        return nil
    }

    /// The data folder: $PLEXFIXER_HOME when the app itself was started with
    /// it (used for testing), else ~/Library/Application Support/Media Fixer.
    public static func homeDirectory(environment: [String: String] = ProcessInfo.processInfo.environment) -> URL {
        if let env = environment["PLEXFIXER_HOME"], !env.isEmpty {
            return URL(fileURLWithPath: (env as NSString).expandingTildeInPath, isDirectory: true)
        }
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support")
        return base.appendingPathComponent("Media Fixer", isDirectory: true)
    }

    /// The pre-rename data folder, ~/Library/Application Support/Plex Fixer.
    static func legacyHomeDirectory() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support")
        return base.appendingPathComponent("Plex Fixer", isDirectory: true)
    }

    /// First launch after the rename: move the old data folder to the new place (copy if moving fails).
    @discardableResult
    public static func migrateLegacyHome(to home: URL, legacy: URL? = nil) -> Bool {
        let fm = FileManager.default
        let old = legacy ?? legacyHomeDirectory()
        guard !fm.fileExists(atPath: home.path), fm.fileExists(atPath: old.path) else { return false }
        do { try fm.moveItem(at: old, to: home); return true } catch {}
        do { try fm.copyItem(at: old, to: home); return true } catch { return false }
    }

    /// /usr/bin/python3 is only a stub that pops up Apple's "install the
    /// developer tools" dialog when the Command Line Tools are missing. It is
    /// real only when `xcode-select -p` succeeds.
    public static func commandLineToolsInstalled() -> Bool {
        let out = QuickRun.run("/usr/bin/xcode-select", ["-p"], timeout: 5)
        let path = out.stdout.trimmingCharacters(in: .whitespacesAndNewlines)
        return out.status == 0 && !path.isEmpty && FileManager.default.fileExists(atPath: path)
    }

    static func systemPythonIsReal() -> Bool { commandLineToolsInstalled() }

    /// Opens Apple's installer for the free Command Line Tools (they include Python 3).
    public static func installCommandLineTools() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
        p.arguments = ["--install"]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try? p.run()
    }

    /// Contents/Resources/runtime inside the app: the standalone Python and ffprobe that ship with it
    /// (absent in slim builds and in development runs).
    public static func bundledRuntimeDirectory(bundle: Bundle = .main) -> URL? {
        guard let dir = bundle.resourceURL?.appendingPathComponent("runtime", isDirectory: true) else { return nil }
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: dir.path, isDirectory: &isDir) && isDir.boolValue ? dir : nil
    }

    #if arch(arm64)
    public static let runningArchitecture = "arm64"
    #else
    public static let runningArchitecture = "x86_64"
    #endif

    /// The bundled python for the chip this app is running on (python-arm64 or python-x86_64).
    public static func bundledPython(bundle: Bundle = .main, architecture: String = runningArchitecture) -> String? {
        guard let dir = bundledRuntimeDirectory(bundle: bundle) else { return nil }
        let path = dir.appendingPathComponent("python-\(architecture)/bin/python3").path
        return FileManager.default.isExecutableFile(atPath: path) ? path : nil
    }

    /// The bundled ffprobe: runtime/ffprobe (universal), else the copy for this chip.
    public static func bundledFFprobe(bundle: Bundle = .main, architecture: String = runningArchitecture) -> String? {
        guard let dir = bundledRuntimeDirectory(bundle: bundle) else { return nil }
        for name in ["ffprobe", "ffprobe-\(architecture)"] {
            let path = dir.appendingPathComponent(name).path
            if FileManager.default.isExecutableFile(atPath: path) { return path }
        }
        return nil
    }

    /// Finds python3 >= 3.9: the bundled one first, then the user's choice, then the usual places.
    /// Runs `python3 -c ...` (a fraction of a second); call off the main thread.
    public static func findPython(userPath: String?, bundle: Bundle = .main) -> Result<(URL, String), LocatorError> {
        var tried: [String] = []
        var candidates: [String] = []
        if let bundled = bundledPython(bundle: bundle) { candidates.append(bundled) }
        if let p = userPath?.trimmingCharacters(in: .whitespaces), !p.isEmpty {
            let full = (p as NSString).expandingTildeInPath
            if !candidates.contains(full) { candidates.append(full) }
        }
        for c in pythonCandidates where !candidates.contains(c) {
            if c == "/usr/bin/python3" && !systemPythonIsReal() { continue }
            candidates.append(c)
        }
        var tooOld: LocatorError?
        for path in candidates {
            tried.append(path)
            guard FileManager.default.isExecutableFile(atPath: path) else { continue }
            guard let version = pythonVersion(path) else { continue }
            let parts = version.split(separator: ".").compactMap { Int($0) }
            if parts.count >= 2, parts[0] > 3 || (parts[0] == 3 && parts[1] >= 9) {
                return .success((URL(fileURLWithPath: path), version))
            }
            if tooOld == nil { tooOld = .pythonTooOld(path: path, version: version) }
        }
        return .failure(tooOld ?? .pythonNotFound(tried: tried))
    }

    /// Where Python may write bytecode caches: ~/Library/Caches/Media Fixer/pycache. Never inside
    /// the app: a __pycache__ folder written into Contents/Resources/runtime breaks the app's signature.
    public static func pycachePrefix() -> URL {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Caches")
        return base.appendingPathComponent("Media Fixer/pycache", isDirectory: true)
    }

    /// The arguments of the version probe: -B (write no bytecode), -E (ignore PYTHON* variables),
    /// -s (no user site-packages), then the one-line script.
    public static let pythonVersionProbeArguments = ["-B", "-E", "-s", "-c", "import sys; print('%d.%d' % sys.version_info[:2])"]

    /// The environment of the version probe: the app's own, plus the no-bytecode settings.
    public static func probeEnvironment(base: [String: String] = ProcessInfo.processInfo.environment) -> [String: String] {
        var env = base
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPYCACHEPREFIX"] = pycachePrefix().path
        env.removeValue(forKey: "PYTHONHOME")
        env.removeValue(forKey: "PYTHONSTARTUP")
        env.removeValue(forKey: "PYTHONPATH")
        return env
    }

    /// "3.14" for a working python, nil otherwise (5 s limit).
    public static func pythonVersion(_ path: String,
                                     base: [String: String] = ProcessInfo.processInfo.environment) -> String? {
        let out = QuickRun.run(path, pythonVersionProbeArguments, environment: probeEnvironment(base: base), timeout: 5)
        guard out.status == 0 else { return nil }
        let v = out.stdout.trimmingCharacters(in: .whitespacesAndNewlines)
        return v.isEmpty ? nil : v
    }

    /// ffprobe: the bundled one first, then the user's choice, then Homebrew's places.
    public static func findFFprobe(userPath: String?, bundle: Bundle = .main) -> String? {
        if let bundled = bundledFFprobe(bundle: bundle) { return bundled }
        if let p = userPath?.trimmingCharacters(in: .whitespaces), !p.isEmpty {
            let full = (p as NSString).expandingTildeInPath
            if FileManager.default.isExecutableFile(atPath: full) { return full }
        }
        for c in ffprobeCandidates where FileManager.default.isExecutableFile(atPath: c) { return c }
        return nil
    }

    /// The environment for every engine run: the app's own environment (so
    /// HOME, LANG ... survive) with the contract's variables on top.
    public static func environment(engineDir: URL, home: URL,
                                   base: [String: String] = ProcessInfo.processInfo.environment) -> [String: String] {
        var env = base
        env["PYTHONPATH"] = engineDir.path
        env["PLEXFIXER_HOME"] = home.path
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPYCACHEPREFIX"] = pycachePrefix().path
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
        env.removeValue(forKey: "PYTHONHOME")
        env.removeValue(forKey: "PYTHONSTARTUP")
        if env["LANG"] == nil { env["LANG"] = "en_US.UTF-8" }
        return env
    }

    /// First launch: make the data folder and copy the bundled fixes.seed.json
    /// to fixes.json when there is none yet.
    @discardableResult
    public static func prepareHome(_ home: URL, bundle: Bundle = .main) -> [String] {
        var notes: [String] = []
        let fm = FileManager.default
        if home.standardizedFileURL == homeDirectory(environment: [:]).standardizedFileURL { migrateLegacyHome(to: home) }
        do {
            try fm.createDirectory(at: home, withIntermediateDirectories: true)
            try fm.createDirectory(at: home.appendingPathComponent("logs"), withIntermediateDirectories: true)
        } catch {
            notes.append(String(localized: "The data folder could not be created: \(error.localizedDescription)"))
            return notes
        }
        let fixes = home.appendingPathComponent("fixes.json")
        if !fm.fileExists(atPath: fixes.path),
           let seed = bundle.url(forResource: "fixes.seed", withExtension: "json") {
            do { try fm.copyItem(at: seed, to: fixes) } catch { notes.append(String(localized: "fixes.json could not be set up: \(error.localizedDescription)")) }
        }
        return notes
    }
}

/// config.local.json in the data folder: {"tmdb_api_key", "fanart_api_key", ...}.
/// Writing keeps every other key that is already there.
public enum LocalConfig {
    public enum ConfigError: Error, LocalizedError, Equatable {
        /// The file exists but is not a JSON object. It is left exactly as it is.
        case unreadable(path: String)

        public var errorDescription: String? {
            switch self {
            case .unreadable(let path):
                return String(localized: "\(path) is not valid settings data, so it was left unchanged. Fix it or move it away, then try again.")
            }
        }
    }

    public static func url(home: URL) -> URL { home.appendingPathComponent("config.local.json") }

    public static func read(home: URL) -> [String: Any] {
        (try? readStrict(home: home)) ?? [:]
    }

    /// [:] when there is no file yet; throws when there is one that cannot be parsed.
    public static func readStrict(home: URL) throws -> [String: Any] {
        let target = url(home: home)
        guard FileManager.default.fileExists(atPath: target.path) else { return [:] }
        guard let data = try? Data(contentsOf: target) else { throw ConfigError.unreadable(path: target.path) }
        if data.allSatisfy({ $0 == 0x20 || $0 == 0x0A || $0 == 0x0D || $0 == 0x09 }) { return [:] }   // empty file
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw ConfigError.unreadable(path: target.path)
        }
        return obj
    }

    /// Changes the given keys (nil or blank removes one) and keeps every other key. Refuses, and
    /// leaves the file untouched, when the existing file cannot be parsed. The file is written with
    /// owner-only permissions (0600) from the start: it holds API keys.
    public static func update(home: URL, _ changes: [String: String?]) throws {
        var obj = try readStrict(home: home)
        for (k, v) in changes {
            if let v, !v.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                obj[k] = v.trimmingCharacters(in: .whitespacesAndNewlines)
            } else {
                obj.removeValue(forKey: k)
            }
        }
        let fm = FileManager.default
        try fm.createDirectory(at: home, withIntermediateDirectories: true)
        let data = try JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys])
        let target = url(home: home)
        let temp = home.appendingPathComponent(".config.local.json.\(UUID().uuidString).tmp")
        let fd = open(temp.path, O_WRONLY | O_CREAT | O_EXCL, 0o600)
        guard fd >= 0 else { throw CocoaError(.fileWriteNoPermission, userInfo: [NSFilePathErrorKey: temp.path]) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        do {
            try handle.write(contentsOf: data)
            try handle.synchronize()
            try handle.close()
            _ = chmod(temp.path, 0o600)   // the umask can only remove bits; make it exact
            guard rename(temp.path, target.path) == 0 else {
                throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: target.path])
            }
        } catch {
            try? fm.removeItem(at: temp)
            throw error
        }
    }
}

/// Runs a short command and collects its output (with a time limit).
public enum QuickRun {
    public struct Output: Sendable { public var status: Int32; public var stdout: String; public var stderr: String }

    public static func run(_ executable: String, _ args: [String], environment: [String: String]? = nil,
                           timeout: TimeInterval = 10) -> Output {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: executable)
        p.arguments = args
        if let environment { p.environment = environment }
        let out = Pipe(), err = Pipe()
        p.standardOutput = out
        p.standardError = err
        p.standardInput = FileHandle.nullDevice
        do { try p.run() } catch { return Output(status: -1, stdout: "", stderr: error.localizedDescription) }
        let group = DispatchGroup()
        var outData = Data(), errData = Data()
        group.enter()
        DispatchQueue.global().async { outData = out.fileHandleForReading.readDataToEndOfFile(); group.leave() }
        group.enter()
        DispatchQueue.global().async { errData = err.fileHandleForReading.readDataToEndOfFile(); group.leave() }
        if group.wait(timeout: .now() + timeout) == .timedOut {
            p.terminate()
            _ = group.wait(timeout: .now() + 2)
            if p.isRunning { kill(p.processIdentifier, SIGKILL) }
            return Output(status: -2, stdout: String(decoding: outData, as: UTF8.self), stderr: "timed out")
        }
        p.waitUntilExit()
        return Output(status: p.terminationStatus, stdout: String(decoding: outData, as: UTF8.self),
                      stderr: String(decoding: errData, as: UTF8.self))
    }
}
