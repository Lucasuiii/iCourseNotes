// Run on the maintainer's Mac. A build only reads a key if explicitly requested.
import Foundation
import CryptoKit
import Security

enum SigningError: Error { case missingKey, keychain(OSStatus), mismatchedKey, invalidCommand }

let query: [String: Any] = [
    kSecClass as String: kSecClassGenericPassword,
    kSecAttrAccount as String: "macOS-releases",
    kSecAttrService as String: "io.github.lucasuiii.icoursenotes.updates.ed25519"
]

func signingKey(create: Bool) throws -> Curve25519.Signing.PrivateKey {
    var lookup = query
    lookup[kSecReturnData as String] = true
    var item: CFTypeRef?
    let status = SecItemCopyMatching(lookup as CFDictionary, &item)
    if status == errSecSuccess, let bytes = item as? Data {
        return try Curve25519.Signing.PrivateKey(rawRepresentation: bytes)
    }
    guard status == errSecItemNotFound else { throw SigningError.keychain(status) }
    guard create else { throw SigningError.missingKey }
    let key = Curve25519.Signing.PrivateKey()
    var attrs = query
    attrs[kSecValueData as String] = key.rawRepresentation
    let added = SecItemAdd(attrs as CFDictionary, nil)
    guard added == errSecSuccess else { throw SigningError.keychain(added) }
    return key
}

do {
    let args = CommandLine.arguments
    if args.count == 2 && args[1] == "init" {
        print(try signingKey(create: true).publicKey.rawRepresentation.base64EncodedString())
    } else if args.count == 4 && args[1] == "sign" {
        let key = try signingKey(create: false)
        guard key.publicKey.rawRepresentation.base64EncodedString() == args[2] else { throw SigningError.mismatchedKey }
        let folder = URL(fileURLWithPath: args[3], isDirectory: true)
        let data = try Data(contentsOf: folder.appending(path: "SHA256SUMS.txt"))
        let signature = try key.signature(for: data)
        guard key.publicKey.isValidSignature(signature, for: data) else { throw SigningError.mismatchedKey }
        try signature.write(to: folder.appending(path: "SHA256SUMS.sig"), options: .atomic)
    } else { throw SigningError.invalidCommand }
} catch {
    FileHandle.standardError.write(Data("Unable to sign release. Check the local signing key and public key.\n".utf8))
    exit(1)
}
