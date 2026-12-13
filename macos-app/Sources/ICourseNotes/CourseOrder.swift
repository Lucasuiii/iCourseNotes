import Foundation

/// Persist only a manual order. Newly discovered courses retain their relative order.
struct CourseOrder: Codable {
    private var lists: [String: [String]] = [:]

    init(_ stored: String) {
        if let saved = try? JSONDecoder().decode(Self.self, from: Data(stored.utf8)) {
            self = saved
        }
    }

    func sorted<T>(_ items: [T], scope: String, id: KeyPath<T, String>) -> [T] {
        guard let order = lists[scope] else { return items }
        return items.sorted {
            (order.firstIndex(of: $0[keyPath: id]) ?? Int.max) <
            (order.firstIndex(of: $1[keyPath: id]) ?? Int.max)
        }
    }

    mutating func save(_ order: [String], scope: String) -> String {
        lists[scope] = order.isEmpty ? nil : order
        return String(decoding: (try? JSONEncoder().encode(self)) ?? Data(), as: UTF8.self)
    }

    static func moving(_ source: String, to target: String, before: Bool, in ids: [String]) -> [String]? {
        guard source != target, let from = ids.firstIndex(of: source),
              let to = ids.firstIndex(of: target) else { return nil }
        var result = ids
        result.remove(at: from)
        let slot = to + (before ? 0 : 1)
        result.insert(source, at: slot > from ? slot - 1 : slot)
        return result
    }
}
