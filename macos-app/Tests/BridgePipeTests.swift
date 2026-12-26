import XCTest
@testable import ICourseNotes

final class BridgePipeTests: XCTestCase {
    private func fixture() throws -> Bridge {
        let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let bridge = Bridge(projectRoot: root, account: LocalAccount(id: UUID()))
        let fm = FileManager.default
        try fm.createDirectory(at: bridge.python.deletingLastPathComponent(), withIntermediateDirectories: true)
        addTeardownBlock { try fm.removeItem(at: root) }
        try """
        #!/usr/bin/python3 -I
        import sys, time
        if sys.argv[-1] == 'partial':
            print('{"ok":', flush=True)
            time.sleep(2)
            sys.exit(0)
        if sys.argv[-1] == 'stall':
            time.sleep(1.5)
        else:
            sys.stderr.write("start")
            sys.stderr.flush()
            time.sleep(0.05)
            sys.stderr.write("end")
            sys.stderr.flush()
            sys.stdout.buffer.write(b'x' * 262144)
            sys.stdout.flush()
        sys.stdout.buffer.write(sys.stdin.buffer.read())
        """.write(to: bridge.python, atomically: true, encoding: .utf8)
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: bridge.python.path)
        return bridge
    }

    func testTimeoutIncludesWritingInput() async throws {
        let bridge = try fixture()
        do {
            _ = try await bridge.raw(["stall"], input: Data(repeating: 65, count: 524288), timeout: 0.5)
            XCTFail("Request succeeded after blocking longer than its timeout")
        } catch let error as BridgeError {
            XCTAssertEqual(error.message, "后端超时")
        }
    }

    func testTimeoutDiscardsPartialResponse() async throws {
        let bridge = try fixture()
        do {
            _ = try await bridge.raw(["partial"], timeout: 0.5)
            XCTFail("Interrupted output must not be decoded as a response")
        } catch let error as BridgeError {
            XCTAssertEqual(error.message, "后端超时")
        }
    }

    func testBothOutputStreamsDrainedBeforeReturn() async throws {
        final class Progress: @unchecked Sendable {
            private let lock = NSLock()
            private var data = Data()
            func record(_ chunk: Data) {
                Thread.sleep(forTimeInterval: 0.3)
                lock.withLock { data.append(chunk) }
            }
            var result: Data { lock.withLock { data } }
        }
        let bridge = try fixture()
        let progress = Progress()
        let input = Data(repeating: 65, count: 524288)
        let data = try await bridge.raw(["echo"], input: input, timeout: 10) { progress.record($0) }
        XCTAssertEqual(data, Data(repeating: 120, count: 262144) + input)
        XCTAssertEqual(progress.result, Data("startend".utf8))
    }
}
