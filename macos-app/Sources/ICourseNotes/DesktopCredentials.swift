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
        guard let command, ["scan", "start", "resume", "reprocess"].contains(command) else { return }
        let saved = try DesktopCredentials(root: root).read()
        let fields = fields(saved, for: command)
        if command != "scan" {
            env[AISettings.routes] = try AISettings.read(saved).resolved(saved[api])
        }
        if !fields.isEmpty {
            env["ICOURSE_MAC_CREDENTIALS"] = fields.keys.sorted().joined(separator: ",")
            env.merge(fields) { _, new in new }
        }
    }

    // Reuse the same literal env parser and input validation as Windows.
    // The helper communicates only over private pipes, never the bridge log.
    func validated(_ draft: Values, importing: Bool = false, check: String = "", term: Int = 0) throws -> Values {
        try exchange(["values": draft, "import": importing, "check": check, "term": term],
                     timeout: ["campus", "courses"].contains(check) ? 330 : 70)
    }

    // Only the bundled helper runs during personal setup. The old project is data, never code.
    func projectOTP(at project: URL, student: String, reveal: Bool) throws -> Values {
        guard let engine, Bridge(projectRoot: engine).bundled, Bridge.isProject(project) else { return [:] }
        return try exchange(["projectOTP": reveal ? "import" : "detect", "engine": project.path,
                             "student": student], timeout: 8)
    }

    private func exchange(_ request: [String: Any], timeout seconds: Double) throws -> Values {
        try Bridge(projectRoot: engine ?? root).exchange("mac_credentials.py", in: root,
                                                        request: request, timeout: seconds)
    }

    static func fields(_ saved: Values, for command: String) -> Values {
        guard ["scan", "start", "resume", "reprocess"].contains(command) else { return [:] }
        var values: Values = [:]
        if let id = saved["STUID"], let password = saved["UISPSW"] {
            values = ["STUID": id, "UISPSW": password, "UIS_OTP_SECRET": saved["UIS_OTP_SECRET"] ?? ""]
        }
        if command != "scan" { values[DesktopCredentials.api] = saved[DesktopCredentials.api] }
        return values
    }
}
