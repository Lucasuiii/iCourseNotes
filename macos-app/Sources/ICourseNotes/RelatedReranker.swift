import Foundation

/// One local, serial worker. Only the selected text and three passages travel over stdin.
final class RelatedReranker: @unchecked Sendable {
    static let shared = RelatedReranker()
    private let queue = DispatchQueue(label: "reader.rerank", qos: .userInitiated)
    private var worker: Worker?
    private var idle: DispatchWorkItem?

    static func reordered<T>(_ items: [T], by order: [Int]) -> [T] {
        let count = min(3, items.count)
        guard order.sorted() == Array(0..<count) else { return items }
        return order.map { items[$0] } + items.dropFirst(count)
    }

    func rank(_ items: [RelatedNoteItem], query: String, bridge: Bridge) async -> [RelatedNoteItem] {
        guard items.count >= 2, !Task.isCancelled else { return items }
        let request = ["query": query, "documents": items.prefix(3).map(\.rankText)] as [String: Any]
        guard let data = try? JSONSerialization.data(withJSONObject: request) else { return items }
        let pending = DispatchWorkItem {}
        return await withTaskCancellationHandler {
            await perform(items, data: data, bridge: bridge, pending: pending)
        } onCancel: {
            pending.cancel()
        }
    }

    private func perform(_ items: [RelatedNoteItem], data: Data, bridge: Bridge,
                         pending: DispatchWorkItem) async -> [RelatedNoteItem] {
        await withCheckedContinuation { continuation in
            queue.async {
                guard !pending.isCancelled else { continuation.resume(returning: items); return }
                self.idle?.cancel()
                do {
                    if self.worker?.root != bridge.projectRoot || self.worker?.process.isRunning != true {
                        self.worker = try Worker(bridge)
                    }
                    guard let worker = self.worker else { throw CocoaError(.fileReadUnknown) }
                    let order = try worker.exchange(data)
                    let release = DispatchWorkItem { self.worker = nil }
                    self.idle = release
                    self.queue.asyncAfter(deadline: .now() + 60, execute: release)
                    continuation.resume(returning: Self.reordered(items, by: order))
                } catch {
                    self.worker = nil
                    continuation.resume(returning: items)
                }
            }
        }
    }

    private final class Worker {
        let root: URL
        let process = Process()
        let input = Pipe()
        let output = Pipe()

        init(_ bridge: Bridge) throws {
            root = bridge.projectRoot
            process.executableURL = bridge.python
            let script = bridge.script.deletingLastPathComponent().appending(path: "related_reranker.py")
            process.arguments = ["-I", "-B", script.path]
            var env = ProcessInfo.processInfo.environment.filter {
                ["HOME", "TMPDIR", "PATH", "LANG", "HF_HOME", "HF_HUB_CACHE"].contains($0.key)
            }
            env["HF_HUB_OFFLINE"] = "1"
            process.environment = env
            process.standardInput = input
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
            try process.run()
        }

        deinit { if process.isRunning { process.terminate() } }

        func exchange(_ data: Data) throws -> [Int] {
            let timeout = DispatchWorkItem { [process] in
                if process.isRunning { process.terminate() }
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + 4, execute: timeout)
            defer { timeout.cancel() }
            try input.fileHandleForWriting.write(contentsOf: data + [10])
            // A three-index response fits in a single atomic pipe write.
            let reply = output.fileHandleForReading.availableData
            return try JSONDecoder().decode([Int].self, from: reply)
        }
    }
}
