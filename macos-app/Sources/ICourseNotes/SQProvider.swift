import Foundation
import os

// A single reader owns the idle pipe. Checked-out pipes are never shared.
final class SQAgentSlot: Sendable {
    final class PipePair: Sendable {
        let process = Process()
        let input = Pipe()
        let output = Pipe()

        func terminate() {
            if process.isRunning { process.terminate() }
        }
        deinit { terminate() }
    }

    private let idle = OSAllocatedUnfairLock<PipePair?>(initialState: nil)

    func take(environment: [String: String]) -> PipePair? {
        let saved = idle.withLock { state in
            defer { state = nil }
            return state
        }
        guard let pair = saved,
              pair.process.isRunning, pair.process.environment == environment else { return nil }
        return pair
    }

    func store(_ pair: PipePair) {
        idle.withLock { $0 = pair }
    }
}


struct SQEvent: Decodable {
    let kind: String
    let text: String
}

protocol SQStreaming: Sendable {
    var label: String { get }
    func stream(_ thread: SQThread) -> AsyncThrowingStream<SQEvent, Error>
}

struct SQProvider: SQStreaming {
    let bridge: Bridge
    let kind: String
    let model: String
    let effort: String?
    let profile: HandoutProfile?
    let slot: SQAgentSlot?

    var label: String { profile?.name ?? (model == "default" ? kind : model) }

    private struct Request: Encodable {
        let thread: SQThread
        let config: AIService
    }

    static func noteAccess(scope: String, readKey: () throws -> String?) throws -> [String: String] {
        guard ["note", "course", "library"].contains(scope) else { return [:] }
        guard let key = try readKey() else { throw BridgeError(message: "无法读取笔记密钥。") }
        return ["DB_ENCRYPTION_KEY": key]
    }

    func stream(_ thread: SQThread) -> AsyncThrowingStream<SQEvent, Error> {
        AsyncThrowingStream { events in
            let active = OSAllocatedUnfairLock<SQAgentSlot.PipePair?>(initialState: nil)
            let worker = Task.detached {
                defer { active.withLock { $0 = nil } }
                do {
                    var env = ProcessInfo.processInfo.environment.filter {
                        ["HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR"].contains($0.key)
                    }
                    if thread.web {
                        env["TAVILY_API_KEY"] = ProcessInfo.processInfo.environment["TAVILY_API_KEY"]
                    }
                    env["PATH"] = bridge.executablePath
                    env["PYTHONDONTWRITEBYTECODE"] = "1"
                    env["PYTHONNOUSERSITE"] = "1"
                    env["ICOURSE_PROJECT_ROOT"] = bridge.projectRoot.path
                    if bridge.personal {
                        env["ICOURSE_ENGINE_ROOT"] = bridge.runtimeRoot.path
                        env["ICOURSE_PERSONAL"] = "1"
                        let access = try Self.noteAccess(scope: thread.scope) {
                            try DesktopCredentials(root: bridge.projectRoot, database: true).read()["key"]
                        }
                        if !access.isEmpty {
                            env["COURSE_IDS"] = bridge.account.defaults.string(forKey: bridge.courseKey)
                            env.merge(access) { _, new in new }
                        }
                    } else {
                        env["DYLD_FALLBACK_LIBRARY_PATH"] = "/opt/homebrew/lib"
                    }
                    let service = try profile.map { try bridge.handoutService(matching: $0).service }
                        ?? AIService(kind: kind, base: "", model: model, effort: effort)
                    var request = thread
                    if slot == nil { request.nativeSession = nil }
                    var payload = try JSONEncoder().encode(Request(thread: request, config: service))
                    let cached = slot?.take(environment: env)
                    let pair = cached ?? SQAgentSlot.PipePair()
                    active.withLock { $0 = pair }
                    let process = pair.process
                    if cached == nil {
                        process.environment = env
                        process.currentDirectoryURL = bridge.projectRoot
                        process.executableURL = bridge.python
                        let script = bridge.script.deletingLastPathComponent().appending(path: "side_question.py")
                        process.arguments = [script.path] + (slot == nil ? [] : ["--live-agent"])
                        process.standardInput = pair.input
                        process.standardOutput = pair.output
                        process.standardError = FileHandle.nullDevice
                        try Task.checkCancellation()
                        try process.run()
                    }
                    try Task.checkCancellation()
                    if slot != nil { payload.append(10) }
                    try pair.input.fileHandleForWriting.write(contentsOf: payload)
                    if slot == nil { try pair.input.fileHandleForWriting.close() }
                    for try await line in pair.output.fileHandleForReading.bytes.lines {
                        try Task.checkCancellation()
                        let event = try JSONDecoder().decode(SQEvent.self, from: Data(line.utf8))
                        if let slot, event.kind == "answer" {
                            active.withLock { $0 = nil }
                            slot.store(pair)
                            events.yield(event)
                            break
                        }
                        events.yield(event)
                    }
                    events.finish()
                } catch { events.finish(throwing: error) }
            }
            events.onTermination = { reason in
                guard case .cancelled = reason else { return }
                worker.cancel()
                active.withLock { $0 }?.terminate()
            }
        }
    }
}
