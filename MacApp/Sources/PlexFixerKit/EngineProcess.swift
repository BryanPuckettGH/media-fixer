import Foundation

/// How an engine run ended.
public struct EngineExit: Sendable, Equatable {
    public var status: Int32            // exit code (130 = stopped with Ctrl-C / SIGINT)
    public var wasSignalled: Bool
    public var done: DoneEvent?          // the last `done` event, if any
    public var errorMessage: String?     // from the last `error` event
    public var textLines: [String]       // stdout lines that were not JSON (older engines)
    public var logURL: URL?
    public var cancelled: Bool

    public init(status: Int32, wasSignalled: Bool = false, done: DoneEvent? = nil, errorMessage: String? = nil,
                textLines: [String] = [], logURL: URL? = nil, cancelled: Bool = false) {
        self.status = status
        self.wasSignalled = wasSignalled
        self.done = done
        self.errorMessage = errorMessage
        self.textLines = textLines
        self.logURL = logURL
        self.cancelled = cancelled
    }

    /// Exit code as the engine means it (a SIGINT death counts as 130).
    public var code: Int {
        if wasSignalled && status == SIGINT { return 130 }
        if wasSignalled { return 128 + Int(status) }
        return Int(status)
    }

    public var succeeded: Bool { code == 0 }
    public var interrupted: Bool { code == 130 || cancelled }
    public var ffprobeMissing: Bool { code == 3 }
}

/// One run of `python3 -B -m plexfixer ...`.
///
/// stdout is read on its own thread until EOF and split into lines at the
/// byte level; each line is parsed as an event and handed to `onEvent` on
/// the main queue, in order. stderr goes straight into a log file (no pipe,
/// so a chatty engine can never stall). `onExit` runs on the main queue
/// after the last event, once stdout is drained and the process has ended.
public final class EngineProcess: @unchecked Sendable {
    public let executable: URL
    public let arguments: [String]
    public let environment: [String: String]
    public let logURL: URL
    public let workingDirectory: URL?

    private let process = Process()
    private let lock = NSLock()
    private var _cancelled = false
    private var started = false

    public init(executable: URL, arguments: [String], environment: [String: String],
                logURL: URL, workingDirectory: URL? = nil) {
        self.executable = executable
        self.arguments = arguments
        self.environment = environment
        self.logURL = logURL
        self.workingDirectory = workingDirectory
    }

    public var commandLine: String { EngineArgs.shellLine(executable: executable.path, arguments: arguments) }
    public var isRunning: Bool { process.isRunning }
    public var processIdentifier: Int32 { process.processIdentifier }
    public var cancelled: Bool { lock.lock(); defer { lock.unlock() }; return _cancelled }

    /// Starts the run. Throws when the program cannot be started at all.
    public func start(queue: DispatchQueue = .main,
                      onEvent: @escaping (EngineEvent) -> Void,
                      onExit: @escaping (EngineExit) -> Void) throws {
        precondition(!started, "an EngineProcess runs once")
        started = true

        let fm = FileManager.default
        try? fm.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        let header = "Media Fixer engine log, \(Date())\n$ \(commandLine)\n\n"
        fm.createFile(atPath: logURL.path, contents: header.data(using: .utf8))
        let logHandle = try FileHandle(forWritingTo: logURL)
        logHandle.seekToEndOfFile()

        let stdoutPipe = Pipe()
        process.executableURL = executable
        process.arguments = arguments
        process.environment = environment
        if let workingDirectory { process.currentDirectoryURL = workingDirectory }
        process.standardOutput = stdoutPipe
        process.standardError = logHandle
        process.standardInput = FileHandle.nullDevice

        do {
            try process.run()
        } catch {
            try? logHandle.close()
            throw error
        }

        let reader = stdoutPipe.fileHandleForReading
        let proc = process
        let thread = Thread { [weak self] in
            var splitter = LineSplitter()
            var lastDone: DoneEvent?
            var lastError: String?
            var text: [String] = []
            func handle(_ lineData: Data) {
                guard !lineData.isEmpty else { return }
                let event: EngineEvent
                if lineData.first == UInt8(ascii: "{"), let ev = EventParser.parse(data: lineData) {
                    event = ev
                } else {
                    let s = String(decoding: lineData, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !s.isEmpty else { return }
                    event = .text(s)
                }
                switch event {
                case .done(let d): lastDone = d
                case .error(_, _, let m): lastError = m
                case .text(let s): if text.count < 50_000 { text.append(s) }
                default: break
                }
                queue.async { onEvent(event) }
            }
            while true {
                let chunk = reader.availableData
                if chunk.isEmpty { break }          // EOF: the engine closed stdout
                for line in splitter.append(chunk) { handle(line) }
            }
            if let tail = splitter.finish() { handle(tail) }
            proc.waitUntilExit()
            try? logHandle.close()
            let exit = EngineExit(status: proc.terminationStatus,
                                  wasSignalled: proc.terminationReason == .uncaughtSignal,
                                  done: lastDone, errorMessage: lastError, textLines: text,
                                  logURL: self?.logURL, cancelled: self?.cancelled ?? false)
            queue.async { onExit(exit) }
        }
        thread.name = "Media Fixer engine reader"
        thread.start()
    }

    /// Asks the engine to stop (SIGINT, like Control-C). It stops between two
    /// moves and keeps its undo list. With `escalateAfter`, sends SIGTERM if
    /// it is still running after that many seconds (only safe for scans).
    public func interrupt(escalateAfter seconds: TimeInterval? = nil) {
        lock.lock(); _cancelled = true; lock.unlock()
        guard process.isRunning else { return }
        process.interrupt()
        if let seconds {
            let proc = process
            DispatchQueue.global().asyncAfter(deadline: .now() + seconds) {
                if proc.isRunning { proc.terminate() }
            }
        }
    }

    /// Hard stop (SIGTERM). Used for scans, which change nothing, and for the
    /// "Stop Now" button after the engine did not answer a normal Stop.
    public func terminate() {
        lock.lock(); _cancelled = true; lock.unlock()
        if process.isRunning { process.terminate() }
    }

    /// Waits (blocking) until the process has ended or the time is up.
    @discardableResult
    public func waitForExit(timeout: TimeInterval) -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while process.isRunning && Date() < deadline { usleep(50_000) }
        return !process.isRunning
    }

    /// The last part of the log (stderr), for error messages.
    public static func logTail(_ url: URL?, maxBytes: Int = 6000) -> String {
        guard let url, let h = try? FileHandle(forReadingFrom: url) else { return "" }
        defer { try? h.close() }
        let size = (try? h.seekToEnd()) ?? 0
        let start = size > UInt64(maxBytes) ? size - UInt64(maxBytes) : 0
        try? h.seek(toOffset: start)
        let data = (try? h.readToEnd()) ?? Data()
        return String(decoding: data, as: UTF8.self)
    }
}

extension EngineProcess {
    /// Runs to the end and returns every event plus the exit (for tests and
    /// short commands like `history`). Must not be called on the main thread
    /// when `queue` is .main.
    public func runCollecting(timeout: TimeInterval) -> (events: [EngineEvent], exit: EngineExit?) {
        let q = DispatchQueue(label: "plexfixer.collect")
        let sem = DispatchSemaphore(value: 0)
        var events: [EngineEvent] = []
        var exit: EngineExit?
        do {
            try start(queue: q, onEvent: { events.append($0) }, onExit: { exit = $0; sem.signal() })
        } catch {
            return ([], nil)
        }
        if sem.wait(timeout: .now() + timeout) == .timedOut {
            terminate()
            _ = sem.wait(timeout: .now() + 3)
        }
        return q.sync { (events, exit) }
    }
}
