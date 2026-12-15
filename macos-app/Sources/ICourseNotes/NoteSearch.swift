import CryptoKit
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

struct RelatedLookupRequest: Sendable, Equatable {
    let requestId: String
    let query: String
    let sourceNoteId: String
    let sourceLectureKey: String
    let sourceHeading: String
    let sourceQuote: String
    let scope: String
    let beforeOnly: Bool
    var annotationIds: [String] = []
    var annotationsOnly = false
}

struct RelatedNoteItem: Encodable, Sendable, Equatable {
    let noteId: String
    let courseTitle: String
    let lectureTitle: String
    let date: String
    let heading: String
    let excerpt: String
    let anchor: String
    let sameLecture: Bool
    // Model input never crosses into the web view.
    let rankText: String
    enum CodingKeys: String, CodingKey {
        case noteId, courseTitle, lectureTitle, date, heading, excerpt, anchor, sameLecture
    }
}

struct RelatedLookupResponse: Encodable, Sendable {
    let token: UUID
    let requestId: String
    let sourceNoteId: String
    let ok: Bool
    let message: String?
    let notes: [RelatedNoteItem]
    var annotationIds: [String] = []
}

struct NoteSearchResult: Identifiable, Sendable {
    var id: String { row.id + ":" + String(ordinal) }
    var ordinal = -1
    var anchor: String? = nil
    let row: NoteRow
    let heading: String?
    let excerpt: String?
    var correction: String? = nil
    var headingPath: String = ""
    var sectionID: String = ""
    var matchedText: String? = nil
    var expandedText: String? = nil
}

struct NoteSearchIndex: Sendable {
    private struct Line: Sendable {
        let heading: String?
        let text: String
        let preview: String?
        let isHeading: Bool
    }

    let omitted: Int
    let mode: RetrievalMode
    private let passages: PassageIndex
    private let entries: [String: [Line]]

    private let hashes: [String: SHA256.Digest]
    let reindexedIDs: Set<String>
    let catalogID: UUID

    func embeddingTexts(rows: [NoteRow]) -> [String] {
        passages.embeddingTexts(titles: Dictionary(rows.map { ($0.id, $0.title) }, uniquingKeysWith: { first,_ in first }))
    }

    init(_ corpus: NoteSearchCorpus, mode: RetrievalMode = .structuredSynonymsBM25,
         previous: NoteSearchIndex? = nil) {
        self.omitted = corpus.omitted
        self.mode = mode
        let base = previous?.mode == mode ? previous : nil
        var index = base?.passages ?? PassageIndex(mode: mode)
        var linesByID = base?.entries ?? [:]
        let digests = Dictionary(corpus.entries.map { ($0.id, SHA256.hash(data: Data($0.summary.utf8))) },
                                 uniquingKeysWith: { first, _ in first })
        if let base, base.hashes == digests { catalogID = base.catalogID } else { catalogID = UUID() }
        hashes = digests
        let changed = Set(digests.keys.filter { digests[$0] != base?.hashes[$0] })
        reindexedIDs = changed
        let obsolete = Set(linesByID.keys.filter { changed.contains($0) || digests[$0] == nil })
        index.removeLectures(obsolete)
        for id in obsolete { linesByID[id] = nil }
        for entry in corpus.entries where changed.contains(entry.id) && linesByID[entry.id] == nil {
            if mode.usesSynonyms { index.registerTerms(id: entry.id, summary: entry.summary) }
            if mode.usesStructuredChunks {
                for chunk in MarkdownChunker.chunk(id: entry.id, markdown: entry.summary) {
                    index.add(chunk: chunk)
                }
            }
            var path: [(depth: Int, title: String)] = []
            let lines = entry.summary.split(whereSeparator: \.isNewline).compactMap { raw -> Line? in
                let source = raw.trimmingCharacters(in: .whitespaces)
                guard !source.isEmpty, !source.hasPrefix("<"), !source.hasPrefix("![") else { return nil }
                let display = source.replacingOccurrences(
                    of: #"^(?:#{1,6}|>|[-+]|\d+\.)\s+"#, with: "", options: .regularExpression
                ).replacingOccurrences(of: #"\[([^\]]+)\]\([^)]*\)"#, with: "$1", options: .regularExpression)
                 .replacingOccurrences(of: "**", with: "")
                 .replacingOccurrences(of: "`", with: "")
                let text = display.replacingOccurrences(of: "$", with: "")
                let depth = source.prefix { $0 == "#" }.count
                let isHeading = (1...6).contains(depth) && source.dropFirst(depth).first?.isWhitespace == true
                if isHeading {
                    while let last = path.last, last.depth >= depth { path.removeLast() }
                    path.append((depth, text))
                } else if !mode.usesStructuredChunks {
                    index.add(id: entry.id, headings: path.map(\.title), text: text)
                }
                return Line(heading: path.last?.title, text: text, preview: display == text && !display.contains("\\") ? nil : display, isHeading: isHeading)
            }
            linesByID[entry.id] = lines.filter(\.isHeading) + lines.filter { !$0.isHeading }
        }
        entries = linesByID
        passages = index
    }

    var passageCount: Int { passages.count }

    func dumpPassages() -> [(ordinal: Int, id: String, headings: [String], text: String, expandedText: String)] {
        passages.passageSnapshots()
    }

    func related(_ query: String, rows: [NoteRow], limit: Int = 8, perLectureLimit: Int = 2, similarities: [Float] = []) -> [NoteSearchResult] {
        let byID = Dictionary(rows.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        return passages.retrieve(query, allowed: Set(byID.keys), titles: byID.mapValues(\.title),
                                 limit: limit, perLectureLimit: perLectureLimit, similarities: similarities).compactMap { hit in
            guard let row = byID[hit.id] else { return nil }
            return NoteSearchResult(ordinal: hit.ordinal, anchor: hit.anchor, row: row,
                                    heading: hit.heading, excerpt: hit.excerpt,
                                    headingPath: hit.headingPath, sectionID: hit.sectionID,
                                    matchedText: hit.matchedText, expandedText: hit.expandedText)
        }
    }

    private static func normalizeSnippet(_ s: String) -> String {
        MarkdownChunker.cleanMarkdown(s).precomposedStringWithCompatibilityMapping.lowercased()
    }

    func lookupRelated(_ request: RelatedLookupRequest, rows: [NoteRow], sourceRow: NoteRow?, limit: Int = 8, similarities: [Float] = []) -> [RelatedNoteItem] {
        let scopedRows = rows.filter { row in
            if request.scope == "course", let src = sourceRow {
                guard row.courseId == src.courseId && row.term == src.term else { return false }
            }
            if request.beforeOnly, let src = sourceRow, !src.date.isEmpty {
                guard !row.date.isEmpty && row.date < src.date else { return false }
            }
            return true
        }
        let candidates = related(request.query, rows: scopedRows, limit: 16, perLectureLimit: 4, similarities: similarities)
        let normQuote = Self.normalizeSnippet(request.sourceQuote)
        let normHead = Self.normalizeSnippet(request.sourceHeading)

        var seenKeys = Set<String>()
        var perLectureCounts: [String: Int] = [:]
        var out: [RelatedNoteItem] = []

        for hit in candidates {
            let sameLecture = (hit.row.id == request.sourceNoteId) ||
                (!request.sourceLectureKey.isEmpty && hit.row.subId == request.sourceLectureKey)
            let hitHeading = hit.heading ?? ""
            if sameLecture {
                let hitBody = Self.normalizeSnippet(hit.matchedText ?? hit.excerpt ?? "")
                let hitNormHead = Self.normalizeSnippet(hitHeading)
                let headMatches = normHead.isEmpty || hitNormHead.isEmpty || normHead == hitNormHead
                if !normQuote.isEmpty {
                    if headMatches && (hitBody.contains(normQuote) || normQuote.contains(hitBody)) {
                        continue
                    }
                } else if !normHead.isEmpty && normHead == hitNormHead {
                    continue
                }
            }
            let dedupKey = "\(hit.row.id)|\(hit.sectionID)|\(hit.anchor ?? "")"
            guard seenKeys.insert(dedupKey).inserted else { continue }
            let supported = similarities.indices.contains(hit.ordinal) && (0.65...1.001).contains(similarities[hit.ordinal])
            guard perLectureCounts[hit.row.id, default: 0] < (supported ? 3 : 2) else { continue }
            perLectureCounts[hit.row.id, default: 0] += 1

            out.append(RelatedNoteItem(
                noteId: hit.row.id,
                courseTitle: hit.row.courseTitle,
                lectureTitle: hit.row.title,
                date: hit.row.date,
                heading: hitHeading,
                excerpt: hit.excerpt ?? "",
                anchor: hit.anchor ?? "",
                sameLecture: sameLecture,
                rankText: hitHeading + " " + String((hit.matchedText ?? hit.excerpt ?? "").prefix(4096))
            ))
            if out.count == limit { break }
        }
        return out
    }

    static func metadataMatches(_ row: NoteRow, query: String) -> Bool {
        [row.courseTitle, row.title, row.date].contains { $0.localizedCaseInsensitiveContains(query) }
    }

    func search(_ query: String, rows: [NoteRow]) -> [NoteSearchResult] {
        let literal = exact(query, rows: rows)
        let titles = Dictionary(rows.map { ($0.id, $0.title) }, uniquingKeysWith: { first,_ in first })
        let alternatives = passages.variants(query, allowed: Set(titles.keys), titles: titles).filter { $0 != query }
        guard let first = alternatives.first else { return literal }
        var ids = Set(literal.map(\.row.id))
        let extra = related(query, rows: rows, perLectureLimit: 1).compactMap { hit -> NoteSearchResult? in
            guard ids.insert(hit.row.id).inserted else { return nil }
            var match = hit
            match.correction = alternatives.first { hit.excerpt?.localizedCaseInsensitiveContains($0) == true } ?? first
            return match
        }
        return literal + extra
    }

    private func exact(_ query: String, rows: [NoteRow]) -> [NoteSearchResult] {
        rows.compactMap { row in
            for line in entries[row.id] ?? [] {
                guard let range = line.text.range(of: query, options: [.caseInsensitive, .widthInsensitive]) else { continue }
                let start = line.text.index(range.lowerBound, offsetBy: -26, limitedBy: line.text.startIndex) ?? line.text.startIndex
                let end = line.text.index(range.upperBound, offsetBy: 42, limitedBy: line.text.endIndex) ?? line.text.endIndex
                let excerpt = (start == line.text.startIndex ? "" : "…") + line.text[start..<end] + (end == line.text.endIndex ? "" : "…")
                return NoteSearchResult(row: row, heading: line.heading, excerpt: line.preview ?? excerpt)
            }
            return Self.metadataMatches(row, query: query) ? NoteSearchResult(row: row, heading: nil, excerpt: nil) : nil
        }
    }
}
