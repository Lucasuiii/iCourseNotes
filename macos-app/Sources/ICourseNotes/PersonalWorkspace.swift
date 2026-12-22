import Foundation
import Security

enum PersonalWorkspace {
    static let root = URL.applicationSupportDirectory.appending(path: "iCourseNotes/Personal", directoryHint: .isDirectory)
    static let preference = "personalWorkspaceEnabled"
    static let courses = "personalCourseIDs"

    static func normalize(_ input: String) throws -> String {
        let parts = input.components(separatedBy: CharacterSet(charactersIn: ",，、").union(.whitespacesAndNewlines))
        var seen = Set<String>()
        var ids: [String] = []
        for part in parts where !part.isEmpty {
            guard part.utf8.count <= 12, part.utf8.allSatisfy({ (48...57).contains($0) }) else {
                throw BridgeError(message: "课程 ID 应为 1 至 12 位数字，请用逗号分隔。")
            }
            if seen.insert(part).inserted { ids.append(part) }
        }
        return ids.joined(separator: ",")
    }

    // The database key must survive a sign-out or a reset of login credentials.
    static func prepare(at url: URL = root, allowRetry: Bool = false) throws -> String {
        let fm = FileManager.default
        let vault = DesktopCredentials(root: url, database: true)
        let settings = try vault.read(allowRetry: allowRetry)
        let key: String
        if let existing = settings["key"], existing.count >= 32 {
            key = existing
        } else {
            guard settings.isEmpty, !fm.fileExists(atPath: url.appending(path: "work").path) else {
                throw BridgeError(message: "找不到个人笔记库密钥。请恢复钥匙串，现有笔记未更改。")
            }
            var bytes = [UInt8](repeating: 0, count: 32)
            guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else {
                throw DesktopCredentials.Failure.keychain
            }
            key = Data(bytes).base64EncodedString()
            try vault.write(["key": key])
        }
        for folder in [url, url.appending(path: "work"), url.appending(path: "outputs")] {
            try fm.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        }
        return key
    }
}
