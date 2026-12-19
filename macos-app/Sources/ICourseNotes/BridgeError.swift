import Foundation

struct BridgeError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}
