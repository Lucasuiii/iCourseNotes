import CryptoKit
import Foundation
import Security

struct DesktopCredentials: Sendable {
    typealias Values = [String: String]
    static let campus = ["STUID", "UISPSW", "UIS_OTP_SECRET"]
    static let api = "DEEPSEEK_API_KEY"
    let root: URL
    var database = false
    var engine: URL?

    enum Failure: Error { case keychain, invalid, unavailable }

    // One atomic record per project. Moving to a different project never
    // silently transfers a campus login or a paid API key.
    private var query: [String: Any] {
        let path = root.resolvingSymlinksInPath().standardizedFileURL.path
        let account = Data(SHA256.hash(data: Data(path.utf8))).base64EncodedString()
        return [kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: database ? "io.github.lucasuiii.icoursenotes.database.v1" : "io.github.lucasuiii.icoursenotes.credentials.v1",
                kSecAttrAccount as String: account]
    }

    func read() throws -> Values {
        var lookup = query
        lookup[kSecReturnData as String] = true
        var item: CFTypeRef?
        let status = SecItemCopyMatching(lookup as CFDictionary, &item)
        if status == errSecItemNotFound { return [:] }
        guard status == errSecSuccess, let data = item as? Data else { throw Failure.keychain }
        return try JSONDecoder().decode(Values.self, from: data)
    }

    func write(_ values: Values) throws {
        if values.isEmpty {
            let status = SecItemDelete(query as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure.keychain }
            return
        }
        let attrs = [kSecValueData as String: try JSONEncoder().encode(values)]
        var status = SecItemUpdate(query as CFDictionary, attrs as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(query.merging(attrs) { _, new in new } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw Failure.keychain }
    }

    static func apply(to env: inout Values, command: String?, root: URL) throws {
        guard let command, ["scan", "start", "resume"].contains(command) else { return }
        let fields = fields(try DesktopCredentials(root: root).read(), for: command)
        if !fields.isEmpty {
            env["ICOURSE_MAC_CREDENTIALS"] = fields.keys.sorted().joined(separator: ",")
            env.merge(fields) { _, new in new }
        }
    }

    // Reuse the same literal env parser and input validation as Windows.
    // The helper communicates only over private pipes, never the bridge log.
    func validated(_ draft: Values, importing: Bool = false, check: String = "", term: Int = 0) throws -> Values {
        try exchange(["values": draft, "import": importing, "check": check, "term": term],
                     timeout: check == "courses" ? 140 : 70)
    }

    // Only the bundled helper runs during personal setup. The old project is data, never code.
    func projectOTP(at project: URL, student: String, reveal: Bool) throws -> Values {
        guard let engine, Bridge(projectRoot: engine).bundled, Bridge.isProject(project) else { return [:] }
        return try exchange(["projectOTP": reveal ? "import" : "detect", "engine": project.path,
                             "student": student], timeout: 8)
    }

    private func exchange(_ request: [String: Any], timeout seconds: Double) throws -> Values {
        let process = Process(), input = Pipe(), output = Pipe()
        let engine = engine ?? root
        process.executableURL = Bridge(projectRoot: engine).python
        process.currentDirectoryURL = root
        let helper = try Bridge(projectRoot: engine).helper("mac_credentials.py")
        process.arguments = ["-I", "-B", helper.path]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        let payload = try JSONSerialization.data(withJSONObject: request)
        try process.run()
        let timeout = DispatchWorkItem { if process.isRunning { process.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + seconds, execute: timeout)
        defer { timeout.cancel() }
        try input.fileHandleForWriting.write(contentsOf: payload)
        try input.fileHandleForWriting.close()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        if process.terminationStatus == 2 { throw Failure.invalid }
        guard process.terminationStatus == 0 else { throw Failure.unavailable }
        return try JSONDecoder().decode(Values.self, from: result)
    }

    static func fields(_ saved: Values, for command: String) -> Values {
        guard ["scan", "start", "resume"].contains(command) else { return [:] }
        var values: Values = [:]
        if let id = saved["STUID"], let password = saved["UISPSW"] {
            values = ["STUID": id, "UISPSW": password, "UIS_OTP_SECRET": saved["UIS_OTP_SECRET"] ?? ""]
        }
        if command != "scan" { values[DesktopCredentials.api] = saved[DesktopCredentials.api] }
        return values
    }
}
