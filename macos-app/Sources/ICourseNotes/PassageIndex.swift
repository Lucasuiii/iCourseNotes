import Foundation

/// Local first-stage retrieval. Each hit retains a literal source span for the reader.
struct PassageIndex: Sendable {
    struct Hit: Sendable {
        let id: String
        let ordinal: Int
        let heading: String?
        let excerpt: String
        let anchor: String
    }
    private struct Passage: Sendable {
        let id: String
        let heading: String?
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

    mutating func add(id: String, heading: String?, text: String) {
        guard !text.isEmpty else { return }
        if let heading {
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
                passages.append(Passage(id: id, heading: heading, text: span, length: words.count))
            }
            if end == text.endIndex { break }
            start = text.index(end, offsetBy: -40)
        }
    }

    func retrieve(_ query: String, allowed: Set<String>, limit: Int = 8) -> [Hit] {
        let terms = Set(Self.tokens(String(query.prefix(180))))
        guard !terms.isEmpty, !allowed.isEmpty, !passages.isEmpty, limit > 0 else { return [] }
        // Compute frequencies inside the selected scope, excluding later lessons even from IDF.
        let scope = allowed.compactMap { sizes[$0] }
        let n = Double(scope.reduce(0) { $0 + $1.count })
        guard n > 0 else { return [] }
        let mean = Double(scope.reduce(0) { $0 + $1.length }) / n
        let coverage = Dictionary(uniqueKeysWithValues: allowed.map { id in
            (id, Double(terms.intersection(headingTerms[id] ?? []).count) / Double(terms.count))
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
        // Prefer an exact phrase and a matching section, then diversify across lectures.
        var ranked: [(index: Int, score: Double)] = []
        for (i, score) in scores {
            let p = passages[i]
            let exact = p.text.localizedCaseInsensitiveContains(query)
            guard exact || overlaps[i, default: 0] >= min(2, terms.count) else { continue }
            let local = Double(terms.intersection(Self.tokens(p.heading ?? "")).count) / Double(terms.count)
            let boost = 1 + 2 * pow(coverage[p.id] ?? 0, 2) + 0.6 * local
            ranked.append((i, (score + (exact ? 6 : 0)) * boost))
        }
        ranked.sort { $0.score == $1.score ? $0.index < $1.index : $0.score > $1.score }
        var counts: [String: Int] = [:]
        var result: [Hit] = []
        for (i, _) in ranked {
            let p = passages[i]
            guard counts[p.id, default: 0] < 2 else { continue }
            let center = p.text.range(of: query, options: .caseInsensitive)?.lowerBound
                ?? terms.compactMap { p.text.range(of: $0, options: .caseInsensitive)?.lowerBound }.min()
                ?? p.text.startIndex
            let start = p.text.index(center, offsetBy: -30, limitedBy: p.text.startIndex) ?? p.text.startIndex
            let excerpt = String(p.text[start...].prefix(120))
            let anchorStart = p.text.index(center, offsetBy: -8, limitedBy: p.text.startIndex) ?? p.text.startIndex
            let anchor = String(p.text[anchorStart...].prefix(32))
            result.append(Hit(id: p.id, ordinal: i, heading: p.heading, excerpt: excerpt, anchor: anchor))
            counts[p.id, default: 0] += 1
            if result.count == limit { break }
        }
        return result
    }
}
