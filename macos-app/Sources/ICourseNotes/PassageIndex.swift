import Foundation

/// Local first-stage retrieval. Each hit retains a literal source span for the reader.
struct PassageIndex: Sendable {
    struct Hit: Sendable {
        let id: String
        let ordinal: Int
        let heading: String?
        let excerpt: String
        let anchor: String
        var matchedText: String = ""
    }
    private struct Passage: Sendable {
        let id: String
        let headings: [String]
        let text: String
        let length: Int
    }
    private struct Posting: Sendable {
        let index: Int
        let count: Int
    }
    private var passages: [Passage] = []
    private var postings: [String: [Posting]] = [:]
    private var sizes: [String: (count: Int, length: Int)] = [:]
    private var sectionStarts: [Int] = []
    private var headingTerms: [String: Set<String>] = [:]

    // Character pairs preserve technical Chinese vocabulary without a network dictionary.
    private static func tokens(_ text: String) -> [String] {
        var output = [String]()
        var last: Unicode.Scalar?
        var word = ""
        func flush() {
            if !word.isEmpty { output.append(word); word = "" }
        }
        for c in text.precomposedStringWithCompatibilityMapping.lowercased().unicodeScalars {
            if (0x3400...0x9fff).contains(c.value) {
                flush()
                if let last { output.append(String(last) + String(c)) }
                last = c
            } else {
                last = nil
                if CharacterSet.alphanumerics.contains(c) { word.unicodeScalars.append(c) }
                else { flush() }
            }
        }
        flush()
        return output
    }

    mutating func add(id: String, headings: [String], text: String) {
        guard !text.isEmpty else { return }
        for heading in headings {
            headingTerms[id, default: []].formUnion(Self.tokens(heading))
        }
        var start = text.startIndex
        while start < text.endIndex {
            let end = text.index(start, offsetBy: 320, limitedBy: text.endIndex) ?? text.endIndex
            let span = String(text[start..<end])
            let words = Self.tokens(span)
            if !words.isEmpty {
                var counts: [String: Int] = [:]
                for term in words { counts[term, default: 0] += 1 }
                for (term, count) in counts {
                    postings[term, default: []].append(Posting(index: passages.count, count: count))
                }
                sizes[id, default: (0,0)].length += words.count
                sizes[id, default: (0,0)].count += 1
                if !headings.isEmpty && (passages.last?.id != id || passages.last?.headings != headings) {
                    sectionStarts.append(passages.count)
                }
                passages.append(Passage(id: id, headings: headings, text: span, length: words.count))
            }
            if end == text.endIndex { break }
            start = text.index(end, offsetBy: -40)
        }
    }

    var count: Int { passages.count }

    func passageSnapshots() -> [(ordinal: Int, id: String, headings: [String], text: String)] {
        passages.enumerated().map { ($0.offset, $0.element.id, $0.element.headings, $0.element.text) }
    }

    func retrieve(_ query: String, allowed: Set<String>, titles: [String:String] = [:], limit: Int = 8, perLectureLimit: Int = 2) -> [Hit] {
        let terms = Set(Self.tokens(String(query.prefix(180))))
        guard !terms.isEmpty, !allowed.isEmpty, !passages.isEmpty, limit > 0 else { return [] }
        // Compute frequencies inside the selected scope, excluding later lessons even from IDF.
        let scope = allowed.compactMap { sizes[$0] }
        let n = Double(scope.reduce(0) { $0 + $1.count })
        guard n > 0 else { return [] }
        let mean = Double(scope.reduce(0) { $0 + $1.length }) / n
        func coverage(_ words: Set<String>) -> Double {
            Double(terms.intersection(words).count) / Double(terms.count)
        }
        let lectureBoost = Dictionary(uniqueKeysWithValues: allowed.map { id in
            let breadth = coverage(headingTerms[id] ?? [])
            let title = coverage(Set(Self.tokens(titles[id] ?? "")))
            return (id, 2 * breadth * breadth + 0.35 * title)
        })
        var scores: [Int: Double] = [:]
        var overlaps: [Int: Int] = [:]
        for term in terms.sorted() {
            guard let hits = postings[term] else { continue }
            let eligible = hits.filter { allowed.contains(passages[$0.index].id) }
            let idf = log((n + 1) / (Double(eligible.count) + 0.5))
            for hit in eligible {
                let tf = Double(hit.count)
                let length = Double(passages[hit.index].length)
                scores[hit.index, default: 0] += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / mean))
                overlaps[hit.index, default: 0] += 1
            }
        }
        // A theorem may be named only in the heading. Return its first passage
        // rather than promoting every paragraph in the section.
        var headingMatches = Set<Int>()
        for i in sectionStarts where allowed.contains(passages[i].id) {
            if passages[i].headings.last?.localizedCaseInsensitiveContains(query) == true {
                scores[i, default: 0] += 3
                headingMatches.insert(i)
            }
        }
        // Prefer an exact phrase and a matching section, then diversify across lectures.
        var ranked: [(index: Int, score: Double)] = []
        for (i, score) in scores {
            let p = passages[i]
            let exact = p.text.localizedCaseInsensitiveContains(query)
            guard exact || headingMatches.contains(i) || overlaps[i, default: 0] >= min(2, terms.count) else { continue }
            // Relative depth works for notes beginning at ### as well as #.
            var boost = 1 + (lectureBoost[p.id] ?? 0)
            for (heading, weight) in zip(p.headings.reversed(), [1.2, 0.6, 0.3]) {
                boost += weight * coverage(Set(Self.tokens(heading)))
            }
            ranked.append((i, (score + (exact ? 6 : 0)) * boost))
        }
        ranked.sort { $0.score == $1.score ? $0.index < $1.index : $0.score > $1.score }
        var counts: [String: Int] = [:]
        var result: [Hit] = []
        for (i, _) in ranked {
            let p = passages[i]
            guard counts[p.id, default: 0] < perLectureLimit else { continue }
            let center = p.text.range(of: query, options: .caseInsensitive)?.lowerBound
                ?? terms.compactMap { p.text.range(of: $0, options: .caseInsensitive)?.lowerBound }.min()
                ?? p.text.startIndex
            let start = p.text.index(center, offsetBy: -30, limitedBy: p.text.startIndex) ?? p.text.startIndex
            let excerpt = String(p.text[start...].prefix(120))
            let anchorStart = p.text.index(center, offsetBy: -8, limitedBy: p.text.startIndex) ?? p.text.startIndex
            let anchor = String(p.text[anchorStart...].prefix(32))
            result.append(Hit(id: p.id, ordinal: i, heading: p.headings.last, excerpt: excerpt, anchor: anchor, matchedText: p.text))
            counts[p.id, default: 0] += 1
            if result.count == limit { break }
        }
        return result
    }
}
