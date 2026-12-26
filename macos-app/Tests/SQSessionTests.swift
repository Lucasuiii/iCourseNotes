import CryptoKit
import XCTest
@testable import ICourseNotes

final class SQSessionTests: XCTestCase {
    @MainActor func testCopyGatingAndConversationLifetime() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = SQVault(file: dir.appending(path: "test.enc"), key: SymmetricKey(size: .bits256))
        let row = NoteRow(subId: "1", courseId: "1", courseTitle: "Fixture", date: "", title: "First",
                          source: .data, status: nil, figures: nil, emailed: false)
        let chat = SQSession()
        var message: [String: Any] = ["type": "questionQuote", "readerID": "d1", "quote": "$x^2$", "copied": true]
        chat.receive(message, row: row, copy: true)
        XCTAssertFalse(chat.open)
        message["copied"] = false
        chat.receive(message, row: row, copy: false)
        XCTAssertTrue(chat.open)
        await chat.resume(vault, noteID: "d1")
        XCTAssertEqual(chat.current.sources.map(\.quote), ["$x^2$"])
        message["copied"] = true
        chat.receive(message, row: row, copy: true)
        message["quote"] = "second"
        chat.receive(message, row: row, copy: false)
        XCTAssertEqual(chat.current.sources.count, 1)
        chat.receive(message, row: row, copy: true)
        XCTAssertEqual(chat.current.sources.count, 2)
        message["quote"] = "$x^2$"
        message["anchor"] = #"{"blockIndex":2}"#
        chat.receive(message, row: row, copy: true)
        chat.receive(message, row: row, copy: true)
        XCTAssertEqual(chat.current.sources.count, 3)
        XCTAssertTrue(chat.current.turns.isEmpty)
        chat.current.draft = "unsent"
        let first = chat.current.id
        chat.create("d1")
        let second = chat.current.id
        chat.rename(first, "saved")
        chat.select(first)
        XCTAssertEqual(chat.current.draft, "unsent")
        chat.archive(first, true)
        XCTAssertEqual(chat.current.id, second)
        chat.archive(first, false)
        chat.select(first)
        chat.create("g1")
        await chat.resume(vault, noteID: "d1")
        XCTAssertEqual(chat.current.id, first)
        XCTAssertEqual(chat.current.title, "saved")
        chat.delete(first)
        XCTAssertFalse(chat.threads.contains { $0.id == first })
        XCTAssertEqual(chat.current.id, second)
        await chat.flush()
        let stored = try await vault.load()
        XCTAssertFalse(stored.contains { $0.id == first })
    }
}
