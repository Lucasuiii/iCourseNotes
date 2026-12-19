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

/// The reader persists term + title keys. Other screens can also match by course ID
/// when the timetable and the note library use different display names.
struct CourseSequence {
    static let preference = "readerCourseOrder"
    private typealias Rank = (term: Int, course: Int)
    private var terms: [String: Int] = [:]
    private var byID: [String: Rank] = [:]
    private var byTitle: [String: Rank] = [:]
    private var byKey: [String: Rank] = [:]
    private(set) var termLabels: [String] = []
    private(set) var titles: [String] = []

    init(rows: [NoteRow] = [], order: CourseOrder = CourseOrder(""), workspace: String = "") {
        let grouped = Dictionary(grouping: rows, by: \.termLabel)
        for term in rows.sorted(by: { $0.term > $1.term }).map(\.termLabel) where terms[term] == nil {
            let index = terms.count
            terms[term] = index
            termLabels.append(term)
            let notes = grouped[term, default: []].sorted {
                if $0.isLocal != $1.isLocal { return !$0.isLocal }
                return $0.term == $1.term ? $0.date > $1.date : $0.term > $1.term
            }
            var seen = Set<String>()
            let courses = notes.filter { seen.insert($0.courseTitle).inserted }
                .map { (key: term + "|" + $0.courseTitle, title: $0.courseTitle) }
            let ordered = order.sorted(courses, scope: workspace + "|" + term, id: \.key)
            for (position, course) in ordered.enumerated() {
                let rank = (index, position)
                byKey[course.key] = rank
                let title = course.title
                if byTitle[title] == nil {
                    byTitle[title] = rank
                    titles.append(title)
                }
            }
            for row in notes where !row.courseId.isEmpty && byID[row.courseId] == nil {
                byID[row.courseId] = byKey[term + "|" + row.courseTitle]
            }
        }
    }

    private func rank(_ term: String, _ id: String, _ title: String) -> Rank {
        if let match = byID[id], term.isEmpty || match.term == terms[term] { return match }
        if term.isEmpty { return byTitle[title] ?? (.max, .max) }
        return byKey[term + "|" + title] ?? (terms[term] ?? .max, .max)
    }

    /// Stable ties preserve lecture order and the caller's fallback for new courses.
    func sorted<T>(_ items: [T], by course: (T) -> (term: String, id: String, title: String)) -> [T] {
        let ranked: [(Rank, T)] = items.map { item in
            let key = course(item)
            return (rank(key.term, key.id, key.title), item)
        }
        return ranked.sorted { $0.0 < $1.0 }.map { $0.1 }
    }

    func exportRows(_ rows: [NoteRow]) -> [NoteRow] {
        let chronological = rows.sorted {
            if $0.courseId == $1.courseId, let a = $0.archiveOrder, let b = $1.archiveOrder { return a < b }
            return ($0.courseTitle, $0.date) < ($1.courseTitle, $1.date)
        }
        return sorted(chronological) { ($0.termLabel, $0.courseId, $0.courseTitle) }
    }
}
