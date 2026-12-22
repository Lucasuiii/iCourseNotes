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

    enum Failure: Error, Equatable {
        case keychain, userCanceled, authFailed, invalid, unavailable

        var message: String {
            switch self {
            case .userCanceled: "已取消钥匙串授权，请在设置中检查凭据或手动重试。"
            case .authFailed: "钥匙串授权失败，请解锁钥匙串或重新允许访问后重试。"
            case .keychain: "无法访问钥匙串，请解锁后重试。"
            case .invalid: "请同时填写学号和密码，并检查 OTP 密钥格式。"
            case .unavailable: "无法启动本地凭据助手，请检查运行环境。"
            }
        }

        var isAuthorizationDenied: Bool {
            self == .userCanceled || self == .authFailed
        }
    }

    static func classify(_ status: OSStatus) -> Failure {
        switch status {
        case errSecUserCanceled: .userCanceled
        case errSecAuthFailed, errSecInteractionNotAllowed: .authFailed
        default: .keychain
        }
    }

    /// In-memory cache for database encryption keys only, keyed by canonical workspace path.
    /// Coalesces concurrent reads and remembers authorization denial until the user retries.
    final class DatabaseKeyCache: @unchecked Sendable {
        static let shared = DatabaseKeyCache()

        private let condition = NSCondition()
        private let readRecord: @Sendable (URL) throws -> Values
        private let writeRecord: @Sendable (URL, Values) throws -> Void
        private var cached: [String: Values] = [:]
        private var inFlightReads: Set<String> = []
        private var inFlightWrites: Set<String> = []
        private var denied: [String: Failure] = [:]
        private var generations: [String: UInt64] = [:]
        private var globalGeneration: UInt64 = 0

        init(
            readRecord: @escaping @Sendable (URL) throws -> Values = { try DesktopCredentials(root: $0, database: true).readRecord() },
            writeRecord: @escaping @Sendable (URL, Values) throws -> Void = { try DesktopCredentials(root: $0, database: true).writeRecord($1) }
        ) {
            self.readRecord = readRecord
            self.writeRecord = writeRecord
        }

        private static func key(for root: URL) -> String {
            root.resolvingSymlinksInPath().standardizedFileURL.path
        }

        private func generation(for key: String) -> (global: UInt64, local: UInt64) {
            (globalGeneration, generations[key, default: 0])
        }

        func read(for root: URL, allowRetry: Bool = false) throws -> Values {
            let key = Self.key(for: root)
            condition.lock()
            if allowRetry { denied.removeValue(forKey: key) }
            while inFlightReads.contains(key) || inFlightWrites.contains(key) { condition.wait() }
            if let existing = cached[key] {
                condition.unlock()
                return existing
            }
            if !allowRetry, let failure = denied[key] {
                condition.unlock()
                throw failure
            }
            let startGeneration = generation(for: key)
            inFlightReads.insert(key)
            condition.unlock()

            do {
                let values = try readRecord(root)
                condition.lock()
                inFlightReads.remove(key)
                let result: Values
                if generation(for: key) == startGeneration {
                    if !values.isEmpty {
                        cached[key] = values
                        denied.removeValue(forKey: key)
                    }
                    result = values
                } else {
                    result = cached[key] ?? values
                }
                condition.broadcast()
                condition.unlock()
                return result
            } catch {
                condition.lock()
                inFlightReads.remove(key)
                if generation(for: key) == startGeneration,
                   let failure = error as? Failure, failure.isAuthorizationDenied {
                    denied[key] = failure
                }
                condition.broadcast()
                condition.unlock()
                throw error
            }
        }

        func write(_ values: Values, for root: URL) throws {
            let key = Self.key(for: root)
            condition.lock()
            while inFlightWrites.contains(key) { condition.wait() }
            inFlightWrites.insert(key)
            generations[key, default: 0] &+= 1
            cached.removeValue(forKey: key)
            condition.unlock()

            do {
                try writeRecord(root, values)
                condition.lock()
                inFlightWrites.remove(key)
                generations[key, default: 0] &+= 1
                if values.isEmpty {
                    cached.removeValue(forKey: key)
                } else {
                    cached[key] = values
                }
                denied.removeValue(forKey: key)
                condition.broadcast()
                condition.unlock()
            } catch {
                condition.lock()
                inFlightWrites.remove(key)
                generations[key, default: 0] &+= 1
                condition.broadcast()
                condition.unlock()
                throw error
            }
        }

        func invalidate(for root: URL? = nil, clearDenied: Bool = true) {
            condition.lock()
            if let root {
                let key = Self.key(for: root)
                generations[key, default: 0] &+= 1
                cached.removeValue(forKey: key)
                if clearDenied { denied.removeValue(forKey: key) }
            } else {
                globalGeneration &+= 1
                cached.removeAll()
                if clearDenied { denied.removeAll() }
            }
            condition.broadcast()
            condition.unlock()
        }

        func isDenied(for root: URL) -> Bool {
            let key = Self.key(for: root)
            condition.lock()
            defer { condition.unlock() }
            return denied[key] != nil
        }

        func hasCachedKey(for root: URL) -> Bool {
            let key = Self.key(for: root)
            condition.lock()
            defer { condition.unlock() }
            return cached[key] != nil
        }
    }

    static func invalidateDatabaseCache(for root: URL? = nil, clearDenied: Bool = true) {
        DatabaseKeyCache.shared.invalidate(for: root, clearDenied: clearDenied)
    }

    static func isDatabaseAccessDenied(for root: URL) -> Bool {
        DatabaseKeyCache.shared.isDenied(for: root)
    }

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

    func read(allowRetry: Bool = false) throws -> Values {
        if database { return try DatabaseKeyCache.shared.read(for: root, allowRetry: allowRetry) }
        let local = try readRecord()
        guard let campusPeer else { return local }
        var merged = Self.combined(local: local, peer: try DesktopCredentials(root: campusPeer).readRecord(), personal: personal)
        if personal, merged["STUID"] == nil, let inherited = try? projectCampus(at: campusPeer) {
            merged.merge(inherited) { current, _ in current }
        }
        return merged
    }

    func write(_ values: Values) throws {
        if database { return try DatabaseKeyCache.shared.write(values, for: root) }
        guard let campusPeer else { return try writeRecord(values) }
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
        try Self.serializedUpdate(read: { try read() }, write: write, transform: transform)
    }

    private func readRecord() throws -> Values {
        var lookup = query
        lookup[kSecReturnData as String] = true
        var item: CFTypeRef?
        let status = SecItemCopyMatching(lookup as CFDictionary, &item)
        if status == errSecItemNotFound { return [:] }
        guard status == errSecSuccess, let data = item as? Data else { throw Self.classify(status) }
        return try JSONDecoder().decode(Values.self, from: data)
    }

    private func writeRecord(_ values: Values) throws {
        if values.isEmpty {
            let status = SecItemDelete(query as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw Self.classify(status) }
            return
        }
        let attrs = [kSecValueData as String: try JSONEncoder().encode(values)]
        var status = SecItemUpdate(query as CFDictionary, attrs as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(query.merging(attrs) { _, new in new } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw Self.classify(status) }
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
