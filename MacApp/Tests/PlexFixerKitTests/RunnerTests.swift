import XCTest
@testable import PlexFixerKit

/// Runs real processes (/bin/sh) through EngineProcess. Every run is bounded.
final class RunnerTests: XCTestCase {
    var tmp: URL!

    override func setUpWithError() throws {
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pf-runner-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: tmp)
    }

    func sh(_ script: String) -> EngineProcess {
        EngineProcess(executable: URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", script],
                      environment: ["PATH": "/usr/bin:/bin"], logURL: tmp.appendingPathComponent("log.txt"))
    }

    func testEventsArriveInOrderAndDoneIsNotLost() throws {
        let script = """
        echo '{"event":"phase","phase":"scan","message":"Reading the folders"}'
        echo 'progress text on stderr' >&2
        i=1; while [ $i -le 200 ]; do echo "{\\"event\\":\\"progress\\",\\"phase\\":\\"probe\\",\\"done\\":$i,\\"total\\":200}"; i=$((i+1)); done
        echo 'a stray line'
        printf '{"event":"done","command":"scan","exit":0,"plan":"/x/plan.json"}'
        exit 0
        """
        let (events, exit) = sh(script).runCollecting(timeout: 20)
        let e = try XCTUnwrap(exit)
        XCTAssertEqual(e.code, 0)
        XCTAssertTrue(e.succeeded)
        XCTAssertEqual(e.done?.plan, "/x/plan.json", "the last line has no newline and must still arrive")
        XCTAssertEqual(events.first, .phase(phase: "scan", message: "Reading the folders"))
        let dones = events.compactMap { ev -> Int? in if case .progress(_, let d, _, _) = ev { return d } else { return nil } }
        XCTAssertEqual(dones, Array(1...200))
        XCTAssertTrue(events.contains(.text("a stray line")))
        if case .done = events.last {} else { XCTFail("done must be the last event") }
        let log = EngineProcess.logTail(e.logURL)
        XCTAssertTrue(log.contains("progress text on stderr"), "stderr goes to the log")
        XCTAssertTrue(log.contains("/bin/sh"), "the log starts with the command line")
    }

    func testExitCodesAndErrorEvent() throws {
        let (_, exit) = sh(#"echo '{"event":"error","command":"scan","exit":3,"message":"ffprobe was not found"}'; exit 3"#).runCollecting(timeout: 10)
        let e = try XCTUnwrap(exit)
        XCTAssertEqual(e.code, 3)
        XCTAssertTrue(e.ffprobeMissing)
        XCTAssertEqual(e.errorMessage, "ffprobe was not found")
        XCTAssertFalse(e.succeeded)
    }

    func testInterruptSendsSigint() throws {
        // The shell traps INT and exits 130 the way Python does on Ctrl-C.
        let p = sh(#"trap 'echo "{\"event\":\"log\",\"level\":\"info\",\"message\":\"stopping\"}"; exit 130' INT; echo '{"event":"phase","phase":"scan"}'; i=0; while [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done; exit 0"#)
        let q = DispatchQueue(label: "t")
        let started = expectation(description: "started")
        let ended = expectation(description: "ended")
        var exit: EngineExit?
        var events: [EngineEvent] = []
        try p.start(queue: q, onEvent: { ev in
            events.append(ev)
            if case .phase = ev { started.fulfill() }
        }, onExit: { exit = $0; ended.fulfill() })
        wait(for: [started], timeout: 5)
        p.interrupt(escalateAfter: 5)
        wait(for: [ended], timeout: 10)
        XCTAssertEqual(exit?.code, 130)
        XCTAssertTrue(exit?.interrupted ?? false)
        XCTAssertTrue(exit?.cancelled ?? false)
        XCTAssertFalse(p.isRunning)
    }

    func testMissingProgramThrows() {
        let p = EngineProcess(executable: URL(fileURLWithPath: "/nonexistent/python3"), arguments: [],
                              environment: [:], logURL: tmp.appendingPathComponent("l.txt"))
        XCTAssertThrowsError(try p.start(onEvent: { _ in }, onExit: { _ in }))
    }

    func testFindsPythonAndEngineOnThisMac() throws {
        guard case .success(let (url, version)) = EngineLocator.findPython(userPath: nil) else {
            throw XCTSkip("no python3 >= 3.9 here")
        }
        XCTAssertTrue(FileManager.default.isExecutableFile(atPath: url.path))
        XCTAssertFalse(version.isEmpty)
        if case .failure(let err) = EngineLocator.findPython(userPath: "/nonexistent/python") {
            XCTFail("a bad user path must fall back to the usual places: \(err)")
        }
        let engine = EngineLocator.engineDirectory(bundle: Bundle(for: RunnerTests.self), environment: [:])
        XCTAssertNotNil(engine, "the project folder has plexfixer/")
    }
}
