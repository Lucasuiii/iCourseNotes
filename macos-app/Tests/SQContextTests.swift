import XCTest
@testable import ICourseNotes

final class SQContextTests: XCTestCase {
    func testSelectionDoesNotRequestDatabaseKey() throws {
        let access = try SQProvider.noteAccess(scope: "selection") {
            XCTFail("Selection-only chat should not access the database key")
            return nil
        }
        XCTAssertTrue(access.isEmpty)
        XCTAssertThrowsError(try SQProvider.noteAccess(scope: "note") { nil })
        let allowed = try SQProvider.noteAccess(scope: "course") { "synthetic" }
        XCTAssertEqual(allowed, ["DB_ENCRYPTION_KEY": "synthetic"])
    }

    func testLivePipeHasOneOwnerAndResetsOnRetry() async throws {
        let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        for folder in ["source", "python/bin", "local-app/bridge"] {
            try FileManager.default.createDirectory(at: root.appending(path: folder), withIntermediateDirectories: true)
        }
        try "fixture".write(to: root.appending(path: "source/revision"), atomically: true, encoding: .utf8)
        try FileManager.default.createSymbolicLink(at: root.appending(path: "python/bin/python3"),
                                                   withDestinationURL: URL(fileURLWithPath: "/usr/bin/python3"))
        let bridge = Bridge(projectRoot: root)
        let script = """
        import sys,json,signal
        signal.alarm(6)
        for i,line in enumerate(sys.stdin, 1):
            json.loads(line)
            print(json.dumps(dict(kind='answer',text=str(i))),flush=True)
        """
        try script.write(to: root.appending(path: "local-app/bridge/side_question.py"), atomically: true, encoding: .utf8)
        let session = await SQSession()
        for (retry, expected) in [(false,"1"), (false,"2"), (true,"1")] {
            let slot = await session.agentSlot(enabled: true, retry: retry)
            let provider = SQProvider(bridge: bridge, kind: "agy", model: "fixture", effort: nil, profile: nil, slot: slot)
            var values = [String]()
            for try await event in provider.stream(SQThread(noteID: "fake")) { values.append(event.text) }
            XCTAssertEqual(values, [expected])
        }
    }
}
