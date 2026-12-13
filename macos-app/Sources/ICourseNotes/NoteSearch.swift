import Foundation

struct NoteSearchCorpus: Decodable, Sendable {
    let ok: Bool
    let entries: [Entry]
    let omitted: Int

    struct Entry: Decodable, Sendable {
        let id: String
        let summary: String
    }
}

struct NoteSearchResult: Identifiable, Sendable {
    var id: String { row.id + ":" + String(ordinal) }
    var ordinal = -1
    var anchor: String? = nil
    let row: NoteRow
    let heading: String?
    let excerpt: String?
    var headingPath: String = ""
    var sectionID: String = ""
    var matchedText: String? = nil
    var expandedText: String? = nil
}

struct NoteSearchIndex: Sendable {
    private struct Line: Sendable {
        let heading: String?
        let text: String
        let isHeading: Bool
    }

    let omitted: Int
    let mode: RetrievalMode
    private let passages: PassageIndex
    private let entries: [String: [Line]]

    init(_ corpus: NoteSearchCorpus, mode: RetrievalMode = .structuredSynonymsBM25) {
        self.omitted = corpus.omitted
        self.mode = mode
        var index = PassageIndex(mode: mode)
        entries = Dictionary(corpus.entries.map { entry in
            if mode.usesStructuredChunks {
                for chunk in MarkdownChunker.chunk(id: entry.id, markdown: entry.summary) {
                    index.add(chunk: chunk)
                }
            }
            var path: [(depth: Int, title: String)] = []
            let lines = entry.summary.split(whereSeparator: \.isNewline).compactMap { raw -> Line? in
                let source = raw.trimmingCharacters(in: .whitespaces)
                guard !source.isEmpty, !source.hasPrefix("<"), !source.hasPrefix("![") else { return nil }
                let text = source.replacingOccurrences(
                    of: #"^(?:#{1,6}|>|[-+]|\d+\.)\s+"#, with: "", options: .regularExpression
                ).replacingOccurrences(of: #"\[([^\]]+)\]\([^)]*\)"#, with: "$1", options: .regularExpression)
                 .replacingOccurrences(of: "**", with: "")
                 .replacingOccurrences(of: "`", with: "")
                 .replacingOccurrences(of: "$", with: "")
                let depth = source.prefix { $0 == "#" }.count
                let isHeading = (1...6).contains(depth) && source.dropFirst(depth).first?.isWhitespace == true
                if isHeading {
                    while let last = path.last, last.depth >= depth { path.removeLast() }
                    path.append((depth, text))
                } else if !mode.usesStructuredChunks {
                    index.add(id: entry.id, headings: path.map(\.title), text: text)
                }
                return Line(heading: path.last?.title, text: text, isHeading: isHeading)
            }
            return (entry.id, lines.filter(\.isHeading) + lines.filter { !$0.isHeading })
        }, uniquingKeysWith: { first, _ in first })
        passages = index
    }

    var passageCount: Int { passages.count }

    func dumpPassages() -> [(ordinal: Int, id: String, headings: [String], text: String)] {
        passages.passageSnapshots()
    }

    func related(_ query: String, rows: [NoteRow], limit: Int = 8, perLectureLimit: Int = 2) -> [NoteSearchResult] {
        let byID = Dictionary(rows.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        return passages.retrieve(query, allowed: Set(byID.keys), titles: byID.mapValues(\.title),
                                 limit: limit, perLectureLimit: perLectureLimit).compactMap { hit in
            guard let row = byID[hit.id] else { return nil }
            return NoteSearchResult(ordinal: hit.ordinal, anchor: hit.anchor, row: row,
                                    heading: hit.heading, excerpt: hit.excerpt,
                                    headingPath: hit.headingPath, sectionID: hit.sectionID,
                                    matchedText: hit.matchedText, expandedText: hit.expandedText)
        }
    }

    static func metadataMatches(_ row: NoteRow, query: String) -> Bool {
        [row.courseTitle, row.title, row.date].contains { $0.localizedCaseInsensitiveContains(query) }
    }

    func search(_ query: String, rows: [NoteRow]) -> [NoteSearchResult] {
        rows.compactMap { row in
            for line in entries[row.id] ?? [] {
                guard let range = line.text.range(of: query, options: [.caseInsensitive, .widthInsensitive]) else { continue }
                let start = line.text.index(range.lowerBound, offsetBy: -26, limitedBy: line.text.startIndex) ?? line.text.startIndex
                let end = line.text.index(range.upperBound, offsetBy: 42, limitedBy: line.text.endIndex) ?? line.text.endIndex
                let excerpt = (start == line.text.startIndex ? "" : "…") + line.text[start..<end] + (end == line.text.endIndex ? "" : "…")
                return NoteSearchResult(row: row, heading: line.heading, excerpt: excerpt)
            }
            return Self.metadataMatches(row, query: query) ? NoteSearchResult(row: row, heading: nil, excerpt: nil) : nil
        }
    }
}
