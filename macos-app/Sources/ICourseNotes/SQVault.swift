import CryptoKit
import Foundation

/// One local vault per account and workspace. Never generate a replacement key for existing data.
actor SQVault {
    private let file: URL
    private var key: SymmetricKey?
    private var unlocked = false

    init(root: URL, account: String) {
        let identity = account + "\n" + root.resolvingSymlinksInPath().standardizedFileURL.path
        let digest = SHA256.hash(data: Data(identity.utf8)).map { String(format: "%02x", $0) }.joined()
        file = URL.applicationSupportDirectory.appending(path: "iCourseNotes/SideQuestions/\(digest)/v1.enc")
    }

    init(file: URL, key: SymmetricKey) {
        self.file = file
        self.key = key
    }

    private func resolveKey() throws -> SymmetricKey {
        if let key { return key }
        let credentials = DesktopCredentials(root: file.deletingLastPathComponent(), database: true)
        let record = try credentials.read()
        let value: SymmetricKey
        if let encoded = record["key"], let bytes = Data(base64Encoded: encoded), bytes.count == 32 {
            value = SymmetricKey(data: bytes)
        } else {
            guard record.isEmpty, !FileManager.default.fileExists(atPath: file.path) else {
                throw BridgeError(message: "找不到对话密钥，请检查钥匙串。")
            }
            value = SymmetricKey(size: .bits256)
            try credentials.write(["key": value.withUnsafeBytes { Data($0).base64EncodedString() }])
        }
        key = value
        return value
    }

    func load() throws -> [SQThread] {
        unlocked = false
        let bytes: Data
        do { bytes = try Data(contentsOf: file) }
        catch CocoaError.fileReadNoSuchFile { unlocked = true; return [] }
        let plaintext = try AES.GCM.open(AES.GCM.SealedBox(combined: bytes), using: resolveKey())
        let result = try JSONDecoder().decode([SQThread].self, from: plaintext)
        unlocked = true
        return result
    }

    func save(_ threads: [SQThread]) throws {
        if !unlocked { _ = try load() }
        if threads.isEmpty && !FileManager.default.fileExists(atPath: file.path) { return }
        var directory = file.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try directory.setResourceValues(values)
        let sealed = try AES.GCM.seal(JSONEncoder().encode(threads), using: resolveKey())
        guard let payload = sealed.combined else { throw CocoaError(.fileWriteUnknown) }
        try payload.write(to: file, options: .atomic)
    }
}
