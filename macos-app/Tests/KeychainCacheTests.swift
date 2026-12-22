import Foundation
import Security
import XCTest
@testable import ICourseNotes

final class KeychainCacheTests: XCTestCase {
    private final class Counter: @unchecked Sendable {
        private let lock = NSLock()
        private var storage = 0
        var value: Int {
            lock.lock()
            defer { lock.unlock() }
            return storage
        }
        func increment() -> Int {
            lock.lock()
            defer { lock.unlock() }
            storage += 1
            return storage
        }
    }

    func testErrorClassificationDistinguishesDenialAndFailure() {
        XCTAssertEqual(DesktopCredentials.classify(errSecUserCanceled), .userCanceled)
        XCTAssertEqual(DesktopCredentials.classify(errSecAuthFailed), .authFailed)
        XCTAssertEqual(DesktopCredentials.classify(errSecInteractionNotAllowed), .authFailed)
        XCTAssertEqual(DesktopCredentials.classify(errSecDecode), .keychain)
        XCTAssertTrue(DesktopCredentials.Failure.userCanceled.isAuthorizationDenied)
        XCTAssertTrue(DesktopCredentials.Failure.authFailed.isAuthorizationDenied)
        XCTAssertFalse(DesktopCredentials.Failure.keychain.isAuthorizationDenied)
        XCTAssertFalse(DesktopCredentials.Failure.invalid.isAuthorizationDenied)
    }

    func testRepeatedReadsReuseCachedDatabaseKey() throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-cache-a")
        let key = String(repeating: "a", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                _ = reads.increment()
                return ["key": key]
            },
            writeRecord: { _, _ in }
        )

        // Simulate startup prepare -> polling -> notes-list -> annotations-list -> note fetch.
        for _ in 0..<5 {
            XCTAssertEqual(try cache.read(for: root), ["key": key])
        }
        XCTAssertEqual(reads.value, 1)
        XCTAssertTrue(cache.hasCachedKey(for: root))
    }

    func testConcurrentReadsCoalesceIntoSingleKeychainLookup() async throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-coalesce")
        let key = String(repeating: "b", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                _ = reads.increment()
                Thread.sleep(forTimeInterval: 0.08)
                return ["key": key]
            },
            writeRecord: { _, _ in }
        )

        let results = try await withThrowingTaskGroup(of: DesktopCredentials.Values.self) { group in
            for _ in 0..<6 {
                group.addTask { try cache.read(for: root) }
            }
            var values: [DesktopCredentials.Values] = []
            for try await value in group { values.append(value) }
            return values
        }

        XCTAssertEqual(results.count, 6)
        XCTAssertTrue(results.allSatisfy { $0 == ["key": key] })
        XCTAssertEqual(reads.value, 1)
    }

    func testWorkspaceSwitchIsolatesAndInvalidatesKeys() throws {
        let reads = Counter()
        let rootA = URL(fileURLWithPath: "/tmp/icn-test-workspace-a")
        let rootB = URL(fileURLWithPath: "/tmp/icn-test-workspace-b")
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { url in
                _ = reads.increment()
                return ["key": url.lastPathComponent + "-" + String(repeating: "k", count: 32)]
            },
            writeRecord: { _, _ in }
        )

        let a1 = try cache.read(for: rootA)
        let b1 = try cache.read(for: rootB)
        XCTAssertNotEqual(a1, b1)
        XCTAssertEqual(reads.value, 2)

        cache.invalidate(for: rootA)
        XCTAssertFalse(cache.hasCachedKey(for: rootA))
        XCTAssertTrue(cache.hasCachedKey(for: rootB))

        // Reading B still hits cache; reading A fetches again.
        XCTAssertEqual(try cache.read(for: rootB), b1)
        XCTAssertEqual(reads.value, 2)
        XCTAssertEqual(try cache.read(for: rootA), a1)
        XCTAssertEqual(reads.value, 3)
    }

    func testUserDenialSuppressesAutomaticRetriesUntilManualRetry() throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-denied")
        let key = String(repeating: "c", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                if reads.increment() == 1 {
                    throw DesktopCredentials.Failure.userCanceled
                }
                return ["key": key]
            },
            writeRecord: { _, _ in }
        )

        XCTAssertThrowsError(try cache.read(for: root)) { error in
            XCTAssertEqual(error as? DesktopCredentials.Failure, .userCanceled)
        }
        XCTAssertTrue(cache.isDenied(for: root))

        // Automatic background retries must not call readRecord again.
        XCTAssertThrowsError(try cache.read(for: root)) { error in
            XCTAssertEqual(error as? DesktopCredentials.Failure, .userCanceled)
        }
        XCTAssertEqual(reads.value, 1)

        // Explicit user retry clears denial and succeeds.
        XCTAssertEqual(try cache.read(for: root, allowRetry: true), ["key": key])
        XCTAssertFalse(cache.isDenied(for: root))
        XCTAssertEqual(reads.value, 2)
    }

    func testWriteRefreshesCacheAndClearsDenialAndDeleteEvicts() throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-write")
        let initial = String(repeating: "1", count: 44)
        let updated = String(repeating: "2", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                let count = reads.increment()
                if count == 1 { throw DesktopCredentials.Failure.authFailed }
                return ["key": initial]
            },
            writeRecord: { _, _ in }
        )

        XCTAssertThrowsError(try cache.read(for: root))
        XCTAssertTrue(cache.isDenied(for: root))

        try cache.write(["key": updated], for: root)
        XCTAssertFalse(cache.isDenied(for: root))
        XCTAssertEqual(try cache.read(for: root), ["key": updated])
        XCTAssertEqual(reads.value, 1)

        try cache.write([:], for: root)
        XCTAssertFalse(cache.hasCachedKey(for: root))
        XCTAssertEqual(try cache.read(for: root), ["key": initial])
        XCTAssertEqual(reads.value, 2)
    }

    func testEmptyRecordIsNotCached() throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-empty")
        let created = String(repeating: "d", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                reads.increment() == 1 ? [:] : ["key": created]
            },
            writeRecord: { _, _ in }
        )

        XCTAssertEqual(try cache.read(for: root), [:])
        XCTAssertFalse(cache.hasCachedKey(for: root))
        XCTAssertEqual(try cache.read(for: root), ["key": created])
        XCTAssertEqual(reads.value, 2)
    }

    func testInFlightReadDoesNotRepopulateCacheAfterInvalidate() async throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-invalidate-inflight")
        let readStarted = DispatchSemaphore(value: 0)
        let allowReadFinish = DispatchSemaphore(value: 0)
        let stale = String(repeating: "s", count: 44)
        let fresh = String(repeating: "f", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                let count = reads.increment()
                if count == 1 {
                    readStarted.signal()
                    allowReadFinish.wait()
                    return ["key": stale]
                }
                return ["key": fresh]
            },
            writeRecord: { _, _ in }
        )

        let task = Task.detached { try cache.read(for: root) }
        XCTAssertEqual(readStarted.wait(timeout: .now() + 2), .success)
        cache.invalidate(for: root)
        allowReadFinish.signal()

        _ = try await task.value
        XCTAssertFalse(cache.hasCachedKey(for: root))
        XCTAssertEqual(try cache.read(for: root), ["key": fresh])
        XCTAssertEqual(reads.value, 2)
    }

    func testGlobalInvalidatePreventsInFlightReadFromRepopulatingCache() async throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-global-invalidate")
        let readStarted = DispatchSemaphore(value: 0)
        let allowReadFinish = DispatchSemaphore(value: 0)
        let stale = String(repeating: "o", count: 44)
        let fresh = String(repeating: "n", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                let count = reads.increment()
                if count == 1 {
                    readStarted.signal()
                    allowReadFinish.wait()
                    return ["key": stale]
                }
                return ["key": fresh]
            },
            writeRecord: { _, _ in }
        )

        let task = Task.detached { try cache.read(for: root) }
        XCTAssertEqual(readStarted.wait(timeout: .now() + 2), .success)
        cache.invalidate(for: nil)
        allowReadFinish.signal()

        _ = try await task.value
        XCTAssertFalse(cache.hasCachedKey(for: root))
        XCTAssertEqual(try cache.read(for: root), ["key": fresh])
        XCTAssertEqual(reads.value, 2)
    }

    func testConcurrentWritePreventsStaleInFlightReadFromOverwritingCache() async throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-write-beats-read")
        let readStarted = DispatchSemaphore(value: 0)
        let allowReadFinish = DispatchSemaphore(value: 0)
        let stale = String(repeating: "1", count: 44)
        let fresh = String(repeating: "2", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                _ = reads.increment()
                readStarted.signal()
                allowReadFinish.wait()
                return ["key": stale]
            },
            writeRecord: { _, _ in }
        )

        let readTask = Task.detached { try cache.read(for: root) }
        XCTAssertEqual(readStarted.wait(timeout: .now() + 2), .success)

        try cache.write(["key": fresh], for: root)
        allowReadFinish.signal()

        let readResult = try await readTask.value
        XCTAssertEqual(readResult, ["key": fresh])
        XCTAssertEqual(try cache.read(for: root), ["key": fresh])
        XCTAssertEqual(reads.value, 1)
    }

    func testReadWaitsForInFlightWriteAndSeesUpdatedValue() async throws {
        let reads = Counter()
        let root = URL(fileURLWithPath: "/tmp/icn-test-read-waits-write")
        let writeStarted = DispatchSemaphore(value: 0)
        let allowWriteFinish = DispatchSemaphore(value: 0)
        let updated = String(repeating: "w", count: 44)
        let cache = DesktopCredentials.DatabaseKeyCache(
            readRecord: { _ in
                _ = reads.increment()
                return ["key": String(repeating: "x", count: 44)]
            },
            writeRecord: { _, _ in
                writeStarted.signal()
                allowWriteFinish.wait()
            }
        )

        let writeTask = Task.detached { try cache.write(["key": updated], for: root) }
        XCTAssertEqual(writeStarted.wait(timeout: .now() + 2), .success)

        let readTask = Task.detached { try cache.read(for: root) }
        // Give the reader a moment to block on the in-flight write.
        try await Task.sleep(for: .milliseconds(50))
        allowWriteFinish.signal()

        try await writeTask.value
        let readResult = try await readTask.value
        XCTAssertEqual(readResult, ["key": updated])
        XCTAssertEqual(reads.value, 0)
    }
}
