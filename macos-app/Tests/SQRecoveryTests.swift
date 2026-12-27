import CryptoKit
import XCTest
@testable import ICourseNotes

private struct ControlledProvider: SQStreaming {
    let label = "Synthetic"
    let events = AsyncThrowingStream<SQEvent, Error>.makeStream()
    func stream(_ thread: SQThread) -> AsyncThrowingStream<SQEvent, Error> { events.stream }
    func emit(_ kind: String, _ text: String) { events.continuation.yield(SQEvent(kind: kind, text: text)) }
}

@MainActor
final class SQRecoveryTests: XCTestCase {
    private func wait(until condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(2)
        while !condition(), ContinuousClock.now < deadline { await Task.yield() }
        XCTAssertTrue(condition())
    }

    func testOnlyCompletedSessionIsRestoredFromEncryptedHistory() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appending(path: "test.enc")
        let vault = SQVault(file: file, key: SymmetricKey(size: .bits256))
        let chat = SQSession()
        await chat.resume(vault, noteID: "d1")
        chat.current.draft = "First"
        let provider = ControlledProvider()
        chat.send(provider, titles: [:])
        provider.emit("checkpoint", "fixture-session")
        provider.emit("answer", "OK")
        provider.events.continuation.finish()
        try await wait { !chat.busy }
        await chat.flush()
        XCTAssertNil(try Data(contentsOf: file).range(of: Data("fixture-session".utf8)))
        let restored = SQSession()
        await restored.resume(vault, noteID: "d1")
        XCTAssertEqual(restored.current.nativeSession, "fixture-session")
        restored.current.draft = "Next"
        let next = ControlledProvider()
        restored.send(next, titles: [:])
        next.emit("checkpoint", "incomplete")
        next.emit("partial", "fragment")
        try await wait { restored.current.turns.last?.answer == "fragment" }
        restored.stop()
        await restored.flush()
        let records = try await vault.load()
        XCTAssertNil(records.first?.nativeSession)
    }

    func testFailedRetryRetainsOriginalIncludingDuringAutosave() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = SQVault(file: dir.appending(path: "test.enc"), key: SymmetricKey(size: .bits256))
        let chat = SQSession()
        await chat.resume(vault, noteID: "d1")
        let original = SQTurn(question: "First", sources: [], model: "Previous", answer: "Correct", favorite: true)
        chat.current.turns = [original]
        chat.current.draft = "Next"
        let provider = ControlledProvider()
        chat.send(provider, titles: [:], retry: true)
        provider.emit("partial", "Unfinished")
        try await wait { chat.current.turns.last?.answer == "Unfinished" }
        chat.persist()
        await chat.flush()
        let stored = try await vault.load()
        XCTAssertEqual(stored.first?.turns, [original])
        provider.emit("error", "Offline")
        provider.events.continuation.finish()
        try await wait { !chat.busy }
        XCTAssertEqual(chat.current.turns, [original])
        XCTAssertEqual(chat.current.draft, "Next")
        await chat.flush()
    }

    func testStoppedRetryAndLateEventsCannotReplaceAnotherModelsResponse() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let session = SQSession()
        await session.resume(SQVault(file: dir.appending(path: "test.enc"), key: SymmetricKey(size: .bits256)), noteID: "d1")
        let saved = SQTurn(question: "第一课", sources: [], model: "A", answer: "原回答")
        session.current.turns = [saved]
        let old = ControlledProvider()
        session.send(old, titles: [:], retry: true)
        old.emit("activity", "正在搜索网页")
        old.emit("summary", "旧摘要")
        old.emit("partial", "重试残缺片段")
        try await wait { session.current.turns.last?.answer == "重试残缺片段" }
        session.stop()
        XCTAssertEqual(session.current.turns, [saved])
        session.create("g1")
        session.current.draft = "第二课"
        let fresh = ControlledProvider()
        session.send(fresh, titles: [:])
        old.emit("answer", "迟到的结果")
        old.events.continuation.finish()
        fresh.emit("context", "第二课")
        fresh.emit("activity", "正在查阅资料")
        try await wait { session.current.turns.last?.activity == "正在查阅资料" }
        fresh.emit("tool", "查阅笔记")
        fresh.emit("summary", "新摘要")
        fresh.emit("answer", "新回答")
        try await wait { !session.busy }
        XCTAssertNil(session.current.turns.last?.activity)
        XCTAssertNotNil(session.current.turns.last?.elapsedMS)
        XCTAssertEqual(session.current.turns.last?.contextNotes, ["第二课"])
        XCTAssertEqual(session.current.turns.last?.tools, ["查阅笔记"])
        XCTAssertEqual(session.current.turns.last?.reasoning, "新摘要")
        XCTAssertEqual(session.current.turns.map(\.answer), ["新回答"])
        XCTAssertEqual(session.others.first?.turns, [saved])
        await session.flush()
    }

    func testSuccessfulModelSwitchPreservesFavorite() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let session = SQSession()
        await session.resume(SQVault(file: dir.appending(path: "test.enc"), key: SymmetricKey(size: .bits256)), noteID: "d1")
        let saved = SQTurn(question: "第一课", sources: [], model: "A", answer: "原回答", favorite: true)
        session.current.turns = [saved]
        let provider = ControlledProvider()
        session.send(provider, titles: [:], retry: true)
        provider.emit("answer", "新回答")
        try await wait { !session.busy }
        XCTAssertEqual(session.current.turns.first, saved)
        XCTAssertEqual(session.current.turns.last?.model, provider.label)
        XCTAssertEqual(session.current.turns.filter(\.favorite), [saved])
        await session.flush()
    }

    func testSuggestedTitleAndManualOverride() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let session = SQSession()
        await session.resume(SQVault(file: dir.appending(path: "t.enc"), key: SymmetricKey(size: .bits256)), noteID: "d1")
        for manual in [false,true] {
            session.create("d1")
            session.current.draft = "Explain this"
            let provider = ControlledProvider()
            session.send(provider, titles: [:])
            if manual { session.rename(session.current.id, "My title") }
            provider.emit("title", "条件概率")
            provider.emit("answer", "Answer")
            try await wait { !session.busy }
            XCTAssertEqual(session.current.title, manual ? "My title" : "条件概率")
            XCTAssertEqual(session.current.turns.last?.answer, "Answer")
        }
        await session.flush()
    }
}
