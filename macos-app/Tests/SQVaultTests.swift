import XCTest
import CryptoKit
@testable import ICourseNotes

final class SQVaultTests: XCTestCase {
    private var dir: URL!, url: URL!
    private let key = SymmetricKey(size: .bits256)

    override func setUpWithError() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("SQVault-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        url = dir.appendingPathComponent("threads.vault")
    }

    override func tearDownWithError() throws {
        if let dir { try? FileManager.default.removeItem(at: dir) }
    }

    private func fixture() -> (SQThread, [String]) {
        let src = SQSource(noteID: "n-sec-1", title: "量子笔记", quote: "波函数坍缩", heading: "二章", anchor: "a-42")
        let ref = SQSource(noteID: "n-ref-2", title: "参考讲义", quote: "正则化推导", heading: "附录", anchor: "a-99")
        let turn = SQTurn(question: "如何推导方程", sources: [src], model: "model-x", answer: "哈密顿算符", tools: ["search"], references: [ref], favorite: true, error: "无错误", elapsedMS: 1234, contextNotes: ["补充讲义"])
        let thread = SQThread(noteID: "n-sec-1", title: "复习对话", updated: Date(timeIntervalSince1970: 1_700_000_000), archived: true, draft: "未发送草稿", sources: [src], turns: [turn], scope: "note", extras: ["ext-7"], transcript: true, annotations: true, figures: false, web: true)
        return (thread, [src.noteID, src.title, src.quote, src.heading, "a-42", ref.noteID, ref.title, ref.quote, "a-99", turn.question, turn.model, turn.answer, "补充讲义", "search", "无错误", thread.title, thread.draft, "ext-7"])
    }

    private func assertLoadFails(key: SymmetricKey, _ msg: String) async {
        do { _ = try await SQVault(file: url, key: key).load(); XCTFail(msg) } catch {}
    }

    func testNoPlaintextAndRoundTrip() async throws {
        let (exp, secrets) = fixture()
        try await SQVault(file: url, key: key).save([exp])
        let raw = try Data(contentsOf: url)
        XCTAssertFalse(raw.isEmpty)
        for s in secrets { XCTAssertNil(raw.range(of: Data(s.utf8)), "密文泄露明文: \(s)") }
        let loaded = try await SQVault(file: url, key: key).load()
        XCTAssertEqual(loaded.count, 1); let act = try XCTUnwrap(loaded.first)
        XCTAssertEqual(act.id, exp.id); XCTAssertEqual(act.noteID, exp.noteID); XCTAssertEqual(act.title, exp.title)
        XCTAssertEqual(act.updated.timeIntervalSince1970, exp.updated.timeIntervalSince1970, accuracy: 1.0)
        XCTAssertEqual(act.archived, exp.archived); XCTAssertEqual(act.draft, exp.draft); XCTAssertEqual(act.sources, exp.sources)
        XCTAssertEqual(act.scope, exp.scope); XCTAssertEqual(act.extras, exp.extras); XCTAssertEqual(act.transcript, exp.transcript)
        XCTAssertEqual(act.annotations, exp.annotations); XCTAssertEqual(act.figures, exp.figures); XCTAssertEqual(act.web, exp.web)
        XCTAssertEqual(act.turns.count, 1); let a = try XCTUnwrap(act.turns.first), e = exp.turns[0]
        XCTAssertEqual(a.elapsedMS, e.elapsedMS); XCTAssertEqual(a.contextNotes, e.contextNotes)
        XCTAssertEqual(a.id, e.id); XCTAssertEqual(a.question, e.question); XCTAssertEqual(a.sources, e.sources)
        XCTAssertEqual(a.model, e.model); XCTAssertEqual(a.answer, e.answer); XCTAssertEqual(a.tools, e.tools)
        XCTAssertEqual(a.references, e.references); XCTAssertEqual(a.favorite, e.favorite); XCTAssertEqual(a.error, e.error)
    }

    func testTamperAndWrongKey() async throws {
        let (t, _) = fixture()
        try await SQVault(file: url, key: key).save([t])
        await assertLoadFails(key: SymmetricKey(size: .bits256), "错误密钥应解密失败")
        var data = try Data(contentsOf: url)
        XCTAssertFalse(data.isEmpty)
        data[data.count / 2] ^= 0xFF
        try data.write(to: url, options: .atomic)
        await assertLoadFails(key: key, "篡改密文应校验失败")
    }

    func testDeletion() async throws {
        let (kept, _) = fixture()
        let vault = SQVault(file: url, key: key)
        try await vault.save([kept, SQThread(noteID: "n-del", title: "待删会话")])
        try await vault.save([kept])
        let afterRemove = try await SQVault(file: url, key: key).load()
        XCTAssertEqual(afterRemove.map(\.id), [kept.id])
        try await vault.save([]); let afterClear = try await SQVault(file: url, key: key).load()
        XCTAssertTrue(afterClear.isEmpty)
        try FileManager.default.removeItem(at: url); let afterFile = try await SQVault(file: url, key: key).load()
        XCTAssertTrue(afterFile.isEmpty)
    }

    func testStaleWriterDoesNotReplaceOtherWindowOrDamagedFile() async throws {
        let first = SQVault(file: url, key: key)
        let second = SQVault(file: url, key: key)
        let (initial, _) = fixture()
        try await first.save([initial])
        _ = try await second.load()
        try await first.save([])
        let latest = try Data(contentsOf: url)
        do {
            try await second.save([initial])
            XCTFail("A stale window saved over the newer conversation history")
        } catch {}
        XCTAssertEqual(try Data(contentsOf: url), latest)
        let damaged = Data(latest.dropLast(2))
        try damaged.write(to: url)
        do {
            try await first.save([initial])
            XCTFail("An unlocked vault overwrote a damaged file")
        } catch {}
        XCTAssertEqual(try Data(contentsOf: url), damaged)
    }

    func testOnlyOneWindowCanCreateHistoryFromSameEmptyRevision() async throws {
        let a = SQVault(file: url, key: key)
        let b = SQVault(file: url, key: key)
        _ = try await a.load()
        _ = try await b.load()
        let winners = await withTaskGroup(of: Bool.self, returning: Int.self) { group in
            for store in [a, b] {
                group.addTask {
                    do { try await store.save([SQThread(noteID: "d1")]); return true }
                    catch { return false }
                }
            }
            var count = 0
            for await success in group where success { count += 1 }
            return count
        }
        XCTAssertEqual(winners, 1)
        let restored = try await a.load()
        XCTAssertEqual(restored.count, 1)
    }
}
