import CryptoKit
import Foundation
import Security

struct DesktopCredentials: Sendable {
    typealias Values = [String: String]
    static let campus = ["STUID", "UISPSW", "UIS_OTP_SECRET"]
    static let api = "DEEPSEEK_API_KEY"
    private static let writeQueue = DispatchQueue(label: "io.github.lucasuiii.icoursenotes.credentials")
    let root: URL
    var database = false
    var engine: URL?
    var campusPeer: URL?
    var personal = false

    enum Failure: Error { case keychain, invalid, unavailable }

    // Keep API keys and database keys in their original workspace records.
    // For a paired installation, the project record owns the shared campus fields.
    private var query: [String: Any] {
        let path = root.resolvingSymlinksInPath().standardizedFileURL.path
        let account = Data(SHA256.hash(data: Data(path.utf8))).base64EncodedString()
        return [kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: database ? "io.github.lucasuiii.icoursenotes.database.v1" : "io.github.lucasuiii.icoursenotes.credentials.v1",
                kSecAttrAccount as String: account]
    }

    static func combined(local: Values, peer: Values, personal: Bool) -> Values {
        let project = personal ? peer : local
        let source = project["STUID"] == nil ? (personal ? local : peer) : project
        var result = local
        for key in campus { result[key] = source[key] }
        return result
    }

    func read() throws -> Values {
        let local = try readRecord()
        guard !database, let campusPeer else { return local }
        var merged = Self.combined(local: local, peer: try DesktopCredentials(root: campusPeer).readRecord(), personal: personal)
        if personal, merged["STUID"] == nil, let inherited = try? projectCampus(at: campusPeer) {
            merged.merge(inherited) { current, _ in current }
        }
        return merged
    }

    func write(_ values: Values) throws {
        guard !database, let campusPeer else { return try writeRecord(values) }
        let peer = DesktopCredentials(root: campusPeer)
        let old = try peer.readRecord()
        let previous = try readRecord()
        let effective = Self.combined(local: previous, peer: old, personal: personal)
        // Saving unrelated settings must not erase a different legacy login.
        if !values.isEmpty && Self.campus.allSatisfy({ values[$0] == effective[$0] }) {
            var preserved = values
            for key in Self.campus { preserved[key] = previous[key] }
            return try writeRecord(preserved)
        }
        var local = values
        var other = old
        for key in Self.campus {
            if personal { local[key] = nil }
            other[key] = personal ? values[key] : nil
        }
        if other != old { try peer.writeRecord(other) }
        do { try writeRecord(local) }
        catch {
            if other != old { try peer.writeRecord(old) }
            throw error
        }
    }

    /// Serializes a read-modify-write cycle against Keychain so concurrent scoped saves
    /// cannot overwrite each other with stale snapshots.
    @discardableResult
    static func serializedUpdate(
        read: () throws -> Values,
        write: (Values) throws -> Void,
        transform: (Values) throws -> Values
    ) throws -> Values {
        try writeQueue.sync {
            let current = try read()
            let next = try transform(current)
            if next != current { try write(next) }
            return next
        }
    }

    @discardableResult
    func update(_ transform: (Values) throws -> Values) throws -> Values {
        try Self.serializedUpdate(read: read, write: write, transform: transform)
    }

    private func readRecord() throws -> Values {
        var lookup = query
        lookup[kSecReturnData as String] = true
        var item: CFTypeRef?
        let status = SecItemCopyMatching(lookup as CFDictionary, &item)
        if status == errSecItemNotFound { return [:] }
        guard status == errSecSuccess, let data = item as? Data else { throw Failure.keychain }
        return try JSONDecoder().decode(Values.self, from: data)
    }

    private func writeRecord(_ values: Values) throws {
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
        try DesktopCredentials(root: root).apply(to: &env, command: command)
    }

    func apply(to env: inout Values, command: String?) throws {
        guard let command, ["scan", "start", "resume", "reprocess"].contains(command) else { return }
        let saved = try read()
        let fields = Self.fields(saved, for: command)
        if command != "scan" {
            env[AISettings.routes] = try AISettings.read(saved).resolved(saved[Self.api])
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
    func projectCampus(at project: URL) throws -> Values {
        guard let engine, Bridge(projectRoot: engine).bundled, Bridge.isProject(project) else { return [:] }
        let values = try exchange(["projectCampus": project.path], timeout: 8)
        return values.filter { Self.campus.contains($0.key) }
    }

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
