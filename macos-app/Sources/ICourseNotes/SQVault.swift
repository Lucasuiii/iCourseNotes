import CryptoKit
import Foundation
import Darwin

/// One local vault per account and workspace. Never generate a replacement key for existing data.
actor SQVault {
    private let file: URL
    private var key: SymmetricKey?
    private var unlocked = false
    private var revision: SHA256.Digest?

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
        guard let bytes = try readFile() else {
            revision = nil
            unlocked = true
            return []
        }
        let plaintext = try AES.GCM.open(AES.GCM.SealedBox(combined: bytes), using: resolveKey())
        let result = try JSONDecoder().decode([SQThread].self, from: plaintext)
        revision = SHA256.hash(data: bytes)
        unlocked = true
        return result
    }

    private func readFile() throws -> Data? {
        do { return try Data(contentsOf: file) }
        catch CocoaError.fileReadNoSuchFile { return nil }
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
        // Atomic replacement changes the inode. Serialize writers on a stable sibling
        // and compare with the exact ciphertext last loaded by this window.
        let lock = open(file.path + ".lock", O_CREAT | O_RDWR | O_EXLOCK | O_CLOEXEC | O_NOFOLLOW, 0o600)
        guard lock >= 0 else { throw CocoaError(.fileWriteUnknown) }
        defer { close(lock) }
        let disk = try readFile().map { SHA256.hash(data: $0) }
        guard disk == revision else {
            throw BridgeError(message: "对话文件已被更改。未覆盖磁盘记录，请复制未保存的内容后重新打开工作区。")
        }
        let sealed = try AES.GCM.seal(JSONEncoder().encode(threads), using: resolveKey())
        guard let payload = sealed.combined else { throw CocoaError(.fileWriteUnknown) }
        try payload.write(to: file, options: .atomic)
        revision = SHA256.hash(data: payload)
    }
}
