import Foundation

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
            let process = Process()
            let worker = Task.detached {
                defer {
                    if process.isRunning { process.terminate() }
                }
                do {
                    let input = Pipe(), output = Pipe()
                    var env = ProcessInfo.processInfo.environment.filter {
                        ["HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR"].contains($0.key)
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
                    let payload = try JSONEncoder().encode(Request(thread: thread, config: service))
                    process.environment = env
                    process.currentDirectoryURL = bridge.projectRoot
                    process.executableURL = bridge.python
                    process.arguments = [bridge.script.deletingLastPathComponent().appending(path: "side_question.py").path]
                    process.standardInput = input
                    process.standardOutput = output
                    process.standardError = FileHandle.nullDevice
                    try Task.checkCancellation()
                    try process.run()
                    try Task.checkCancellation()
                    try input.fileHandleForWriting.write(contentsOf: payload)
                    try input.fileHandleForWriting.close()
                    for try await line in output.fileHandleForReading.bytes.lines {
                        try Task.checkCancellation()
                        let event = try JSONDecoder().decode(SQEvent.self, from: Data(line.utf8))
                        events.yield(event)
                    }
                    events.finish()
                } catch { events.finish(throwing: error) }
            }
            events.onTermination = { _ in
                worker.cancel()
                if process.isRunning { process.terminate() }
            }
        }
    }
}
