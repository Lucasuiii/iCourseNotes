import Foundation

/// One optional local CPU index. A cold catalog never blocks keyword results.
/// Ordinals are valid only for the exact workspace, passage order and titles.
final class SemanticReader: @unchecked Sendable {
    static let shared = SemanticReader()
    private let queue = DispatchQueue(label: "reader.embedding", qos: .utility)
    private let lock = NSLock()
    private var busy = false
    private var building: UUID?
    static let finished = Notification.Name("ICourseSemanticCatalogReady")

    func isBuilding(_ id: UUID) -> Bool { lock.withLock { building == id } }

    private func reserve() -> Bool {
        lock.withLock {
            guard !busy else { return false }
            busy = true
            return true
        }
    }
    private var worker: Worker?
    private var expiry: DispatchWorkItem?

    private struct Key: Equatable {
        let root: URL
        let catalog: UUID
        let titles: [String:String]
    }

    func scores(for query: String, index: NoteSearchIndex, rows: [NoteRow], bridge: Bridge) async -> [Float] {
        let folder = bridge.runtimeRoot.appending(path: "work/local-runtime/bge-small-zh-v1.5")
        guard !Task.isCancelled, (1...30000).contains(index.passageCount),
              FileManager.default.isReadableFile(atPath: folder.appending(path: "model_quantized.onnx").path),
              reserve() else { return [] }
        let key = Key(root: bridge.projectRoot, catalog: index.catalogID,
                      titles: Dictionary(rows.map { ($0.id, $0.title) }, uniquingKeysWith: { a, _ in a }))
        return await withCheckedContinuation { resume in
            queue.async { [self] in
                defer { self.lock.withLock { self.busy = false } }
                self.expiry?.cancel()
                let release = DispatchWorkItem { [weak self] in self?.worker = nil }
                self.expiry = release
                self.queue.asyncAfter(deadline: .now() + 600, execute: release)
                guard let worker = self.worker, worker.key == key, worker.process.isRunning else {
                    self.lock.withLock { self.building = key.catalog }
                    resume.resume(returning: [])
                    self.worker = nil
                    self.worker = try? Worker(key, bridge, folder, index.embeddingTexts(rows: rows))
                    self.lock.withLock { self.building = nil }
                    let ready = self.worker != nil
                    DispatchQueue.main.async {
                        NotificationCenter.default.post(name: Self.finished, object: key.catalog, userInfo: ["ready":ready])
                    }
                    return
                }
                do {
                    let bytes = try worker.exchange(String(query.prefix(180)), count: index.passageCount * 4, timeout: 2)
                    var scores = [Float](repeating: 0, count: index.passageCount)
                    _ = scores.withUnsafeMutableBytes { bytes.copyBytes(to: $0) }
                    resume.resume(returning: scores)
                } catch {
                    self.worker = nil
                    resume.resume(returning: [])
                }
            }
        }
    }

    private final class Worker {
        let key: Key
        let process = Process()
        private let input = Pipe()
        private let output = Pipe()

        init(_ key: Key, _ bridge: Bridge, _ folder: URL, _ texts: [String]) throws {
            self.key = key
            process.executableURL = bridge.python
            let script = bridge.script.deletingLastPathComponent().appending(path: "semantic_index.py")
            process.arguments = ["-I", "-B", script.path, folder.path]
            process.environment = ["PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1"]
            process.qualityOfService = .utility
            process.standardInput = input
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
            try process.run()
            guard try exchange(texts, count: 1, timeout: 480) == Data([49]) else {
                throw CocoaError(.fileReadCorruptFile)
            }
        }

        deinit { if process.isRunning { process.terminate() } }

        func exchange<T: Encodable>(_ request: T, count: Int, timeout: TimeInterval) throws -> Data {
            let timer = DispatchWorkItem { [process] in if process.isRunning { process.terminate() } }
            DispatchQueue.global().asyncAfter(deadline: .now() + timeout, execute: timer)
            defer { timer.cancel() }
            try input.fileHandleForWriting.write(contentsOf: JSONEncoder().encode(request) + [10])
            var bytes = Data()
            while bytes.count < count {
                guard let chunk = try output.fileHandleForReading.read(upToCount: count - bytes.count),
                      !chunk.isEmpty else { throw CocoaError(.fileReadCorruptFile) }
                bytes.append(chunk)
            }
            return bytes
        }
    }
}
