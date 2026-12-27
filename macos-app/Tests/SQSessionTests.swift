import CryptoKit
import XCTest
@testable import ICourseNotes

final class SQSessionTests: XCTestCase {
    @MainActor func testReplySelectionSurvivesEncryptedDraftRestore() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = SQVault(file: dir.appending(path: "draft.enc"), key: SymmetricKey(size: .bits256))
        let chat = SQSession()
        await chat.resume(vault, noteID: "d1")
        let turn = SQTurn(question: "问题", sources: [], model: "fixture", answer: "前文 $x^2$ 结尾")
        chat.current.turns = [turn]
        chat.current.draft = "保留草稿"
        chat.followUp(UUID(), text: "其他会话", block: 1)
        chat.followUp(turn.id, text: "$x^2$", block: 1)
        chat.followUp(turn.id, text: "$x^2$", block: 1)
        await chat.flush()
        let restored = SQSession()
        await restored.resume(vault, noteID: "d1")
        XCTAssertEqual(restored.current.draft, "保留草稿")
        XCTAssertEqual(restored.current.turns.count, 1)
        XCTAssertEqual(restored.current.sources.map(\.replyID), [turn.id])
        XCTAssertEqual(restored.current.sources.first?.quote, "$x^2$")
    }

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
        XCTAssertTrue(chat.threads.isEmpty)
        XCTAssertEqual(chat.savedDrafts.map(\.id), [first])
        chat.rename(first, "saved")
        chat.select(first)
        XCTAssertEqual(chat.current.draft, "unsent")
        chat.archive(first, true)
        XCTAssertFalse(chat.current.hasContent)
        chat.archive(first, false)
        chat.select(first)
        chat.create("g1")
        await chat.resume(vault, noteID: "d1")
        XCTAssertEqual(chat.current.id, first)
        XCTAssertEqual(chat.current.title, "saved")
        chat.delete(first)
        XCTAssertFalse(chat.threads.contains { $0.id == first })
        XCTAssertFalse(chat.current.hasContent)
        await chat.flush()
        let stored = try await vault.load()
        XCTAssertFalse(stored.contains { $0.id == first })
    }

    @MainActor
    func testEmptyCreateAndDraftPersistence() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let url = dir.appending(path: "test.enc")
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = SQVault(file: url, key: SymmetricKey(size: .bits256))

        let s = SQSession()
        await s.resume(vault, noteID: "a")
        s.create("a")
        s.persist()
        s.create("a")
        s.persist()
        await s.flush()
        XCTAssertFalse(FileManager.default.fileExists(atPath: url.path))
        let empty = try await vault.load()
        XCTAssertTrue(empty.isEmpty)
        XCTAssertTrue(s.threads.isEmpty)

        s.current.draft = "hello"
        let draftID = s.current.id
        s.persist()
        await s.flush()
        let saved = try await vault.load()
        XCTAssertEqual(saved.count, 1)
        XCTAssertTrue(s.threads.isEmpty)

        await s.resume(vault, noteID: "b")
        XCTAssertTrue(s.current.draft.isEmpty)
        XCTAssertTrue(s.threads.isEmpty)

        await s.resume(vault, noteID: "a")
        XCTAssertEqual(s.current.id, draftID)
        XCTAssertEqual(s.current.draft, "hello")
        XCTAssertTrue(s.threads.isEmpty)

        await s.flush()
        let r = SQSession()
        await r.resume(vault, noteID: "a")
        XCTAssertEqual(r.current.id, draftID)
        XCTAssertEqual(r.current.draft, "hello")
        XCTAssertTrue(r.threads.isEmpty)

        r.current.draft = ""
        r.persist()
        await r.flush()
        let cleared = try await vault.load()
        XCTAssertTrue(cleared.isEmpty)
        XCTAssertTrue(r.threads.isEmpty)

        // Clearing text must not widen a deliberately restricted scope on reopen.
        r.current.scope = "selection"
        r.persist()
        await r.flush()
        let restricted = try await vault.load()
        XCTAssertEqual(restricted.first?.scope, "selection")
        XCTAssertTrue(r.threads.isEmpty)

        var sent = SQThread(noteID: "a")
        sent.turns = [SQTurn(question: "Hello", sources: [], model: "fixture")]
        let placeholder = SQThread(noteID: "a", explicitlyCreated: true, draft: "  ")
        try await vault.save([placeholder, sent])
        let restored = SQSession()
        await restored.resume(vault, noteID: "a")
        XCTAssertEqual(restored.current.id, sent.id)
        restored.create("a")
        XCTAssertEqual(restored.threads.map(\.id), [sent.id])
        XCTAssertTrue(restored.savedDrafts.isEmpty)
        restored.delete(sent.id)
        await restored.flush()
        let final = try await vault.load()
        XCTAssertTrue(final.isEmpty)
    }
}
