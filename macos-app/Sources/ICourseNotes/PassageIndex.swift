import Foundation
import JavaScriptCore

/// The same query policy runs in WebKit, Qt, Pages and the native passage index.
/// Failure to load the packaged module leaves lexical search intact.
private final class ReaderPolicy: @unchecked Sendable {
    static let shared = ReaderPolicy()
    private let module: JSValue?
    private let lock = NSLock()

    private init() {
        let bundle = Bundle.main
        var file = bundle.resourceURL?.appending(path: "web/retrieval.js")
        #if DEBUG
        if bundle.bundleURL.pathExtension != "app" {
            file = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
                .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
                .appending(path: "frontend/reader/retrieval.js")
        }
        #endif
        guard let file, let script = try? String(contentsOf: file, encoding: .utf8),
              let context = JSContext() else { module = nil; return }
        module = context.evaluateScript("var window = this;\n" + script + "\nICS.retrieval")
    }

    func mayExpand(_ query: String) -> Bool {
        lock.withLock { module?.invokeMethod("mayExpand", withArguments: [query])?.toBool() == true }
    }

    func vocabulary(_ text: String) -> Set<String> {
        lock.withLock {
            Set(module?.invokeMethod("vocabulary", withArguments: [text])?.toArray() as? [String] ?? [])
        }
    }

    func variants(_ query: String, words: Set<String>) -> [String] {
        lock.withLock {
            module?.invokeMethod("variants", withArguments: [query, Array(words)])?.toArray() as? [String] ?? [query]
        }
    }

    func blend(_ query: String, lexical: [Int], dense: [[Double]]) -> [Int] {
        lock.withLock {
            module?.invokeMethod("blend", withArguments: [query, lexical, dense])?.toArray() as? [Int] ?? lexical
        }
    }
}


enum RetrievalMode: String, Sendable, CaseIterable {
    case baselineBM25 = "baseline_bm25"
    case structuredBM25 = "structured_bm25"
    case structuredSynonymsBM25 = "structured_syn_bm25"

    var usesStructuredChunks: Bool { self != .baselineBM25 }
    var usesSynonyms: Bool { self == .structuredSynonymsBM25 }
}

/// Local first-stage retrieval. Each hit retains a literal source span for the reader.
struct PassageIndex: Sendable {
    struct Hit: Sendable {
        let id: String
        let ordinal: Int
        let heading: String?
        let headingPath: String
        let sectionID: String
        let excerpt: String
        let anchor: String
        var matchedText: String = ""
        var expandedText: String = ""
        var isCallout: Bool = false
    }

    private struct Passage: Sendable {
        let id: String
        let sectionID: String
        let parentSectionID: String?
        let headingDepth: Int
        let headings: [String]
        let headingPath: String
        let role: MarkdownChunker.Role
        let text: String
        var preview: String? = nil
        let length: Int
        let isCallout: Bool
    }

    private struct Posting: Sendable {
        let index: Int
        let count: Int
    }

    let mode: RetrievalMode
    private var passages: [Passage] = []
    private var postings: [String: [Posting]] = [:]
    private var aliasPostings: [String: [Posting]] = [:]
    private var sizes: [String: (count: Int, length: Int)] = [:]
    private var sectionStarts: [Int] = []
    private var sectionChunks: [String: [Int]] = [:]
    private var sectionHeadingTokens: [String: Set<String>] = [:]
    private var childSections: [String: [String]] = [:]
    private var vocabulary: [String: Set<String>] = [:]
    private var headingTerms: [String: Set<String>] = [:]
    private var syntheticSectionSeq = 0
    private var lastManualSection: (id: String, headings: [String], sectionID: String)?

    init(mode: RetrievalMode = .structuredSynonymsBM25) {
        self.mode = mode
    }

    var count: Int { passages.count }

    func embeddingTexts(titles: [String:String]) -> [String] {
        passages.map { ([titles[$0.id] ?? ""] + $0.headings + [$0.text]).joined(separator: "\n") }
    }

    mutating func registerTerms(id: String, summary: String) {
        vocabulary[id] = ReaderPolicy.shared.vocabulary(summary)
    }

    func variants(_ query: String, allowed: Set<String>, titles: [String:String]) -> [String] {
        guard mode.usesSynonyms, ReaderPolicy.shared.mayExpand(query) else { return [query] }
        var terms = ReaderPolicy.shared.vocabulary(allowed.compactMap { titles[$0] }.joined(separator: " "))
        for id in allowed { terms.formUnion(vocabulary[id] ?? []) }
        return ReaderPolicy.shared.variants(query, words: terms)
    }

    func passageSnapshots() -> [(ordinal: Int, id: String, headings: [String], text: String, expandedText: String)] {
        passages.enumerated().map { i, passage in
            (i, passage.id, passage.headings, passage.text,
             mode.usesStructuredChunks ? expandedContext(for: i) : passage.text)
        }
    }

    // Character pairs preserve technical Chinese vocabulary without a network dictionary.
    static func tokens(_ text: String, normalizeMath: Bool = false) -> [String] {
        let prepared = normalizeMath ? normalizeMathExpressions(text) : text
        var output = [String]()
        var last: Unicode.Scalar?
        var word = ""
        func flush() {
            if !word.isEmpty { output.append(word); word = "" }
        }
        for c in prepared.precomposedStringWithCompatibilityMapping.lowercased().unicodeScalars {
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

    private static let scriptFoldRegex = try! NSRegularExpression(pattern: #"([A-Za-z])\s*[\^_]\s*\{?([0-9]+)\}?"#)
    private static let latexMacroRegex = try! NSRegularExpression(pattern: #"\\(?:mathbb|mathcal|mathrm|mathbf|boldsymbol|operatorname|text)\s*\{([^{}]*)\}"#)

    private static func normalizeMathExpressions(_ text: String) -> String {
        var s = text
        // Keep L^1 / L¹ and L^2 / L² distinct while folding ^/_ superscripts/subscripts onto base letter.
        if s.contains("^") || s.contains("_") {
            s = scriptFoldRegex.stringByReplacingMatches(in: s, range: NSRange(s.startIndex..<s.endIndex, in: s), withTemplate: "$1$2")
        }
        if s.contains("\\") {
            s = latexMacroRegex.stringByReplacingMatches(in: s, range: NSRange(s.startIndex..<s.endIndex, in: s), withTemplate: " $1 ")
        }
        return s
    }

    private static let rawSynonymPairs: [(alias: String, wordTokens: [String], substrings: [String])] = [
        ("__syn_as", [], ["a.s.", "几乎必然", "\\xrightarrow{a.s.}"]),
        ("__syn_ae", [], ["a.e.", "几乎处处"]),
        ("__syn_iid", ["iid"], ["i.i.d.", "独立同分布"]),
        ("__syn_clt", ["clt"], ["中心极限定理"]),
        ("__syn_wlln", ["wlln"], ["弱大数定律"]),
        ("__syn_slln", ["slln"], ["强大数定律"]),
        ("__syn_mct", ["mct"], ["单调收敛定理"]),
        ("__syn_dct", ["dct"], ["控制收敛定理"]),
        ("__syn_cdf", ["cdf"], ["累积分布函数", "分布函数"]),
        ("__syn_ui", ["ui"], ["一致可积"]),
        ("__syn_indicator", [], ["示性函数", "指示函数", "mathbf{1}", "mathbb{1}"]),
        ("__syn_inprob", [], ["依概率收敛", "\\xrightarrow{p}", "\\stackrel{p}{\\to}"]),
        ("__syn_indist", [], ["依分布收敛", "弱收敛", "\\xrightarrow{d}", "\\stackrel{d}{\\to}"]),
        ("__syn_var", ["var"], ["方差"]),
        ("__syn_cov", ["cov"], ["协方差"]),
    ]

    static func aliasTokens(for text: String, tokenSet: Set<String>? = nil) -> [String] {
        let lower = text.precomposedStringWithCompatibilityMapping.lowercased()
        let wordSet = tokenSet ?? Set(tokens(lower, normalizeMath: false))
        let hasDot = lower.contains(".")
        let hasSlash = lower.contains("\\")
        var out: [String] = []
        for group in rawSynonymPairs {
            if group.wordTokens.contains(where: { wordSet.contains($0) }) ||
               group.substrings.contains(where: { pat in
                   if pat.contains(".") && !hasDot { return false }
                   if pat.contains("\\") && !hasSlash { return false }
                   return lower.contains(pat)
               }) {
                out.append(group.alias)
            }
        }
        return out
    }

    mutating func add(id: String, headings: [String], text: String) {
        guard !text.isEmpty else { return }
        let useNorm = mode.usesStructuredChunks
        for heading in headings {
            headingTerms[id, default: []].formUnion(Self.tokens(heading, normalizeMath: useNorm))
        }
        if !mode.usesStructuredChunks {
            var start = text.startIndex
            while start < text.endIndex {
                let end = text.index(start, offsetBy: 320, limitedBy: text.endIndex) ?? text.endIndex
                let span = String(text[start..<end])
                let words = Self.tokens(span, normalizeMath: false)
                if !words.isEmpty {
                    let pIndex = passages.count
                    recordTerms(words: words, aliases: [], passageIndex: pIndex, id: id)
                    if !headings.isEmpty && (passages.last?.id != id || passages.last?.headings != headings) {
                        sectionStarts.append(pIndex)
                    }
                    syntheticSectionSeq += 1
                    let secID = "\(id)#raw\(syntheticSectionSeq)"
                    sectionChunks[secID, default: []].append(pIndex)
                    sectionHeadingTokens[secID] = headings.reduce(into: Set<String>()) { $0.formUnion(Self.tokens($1, normalizeMath: false)) }
                    passages.append(Passage(
                        id: id, sectionID: secID, parentSectionID: nil, headingDepth: headings.count,
                        headings: headings, headingPath: headings.joined(separator: " / "),
                        role: .prose,
                        text: span, length: words.count, isCallout: false
                    ))
                }
                if end == text.endIndex { break }
                start = text.index(end, offsetBy: -40)
            }
            return
        }

        let secID: String
        if let prev = lastManualSection, prev.id == id, prev.headings == headings {
            secID = prev.sectionID
        } else {
            syntheticSectionSeq += 1
            secID = "\(id)#manual\(syntheticSectionSeq)"
            lastManualSection = (id, headings, secID)
        }
        let chunk = MarkdownChunker.Chunk(
            lectureID: id,
            sectionID: secID,
            parentSectionID: nil,
            headingDepth: headings.count,
            headings: headings,
            disambiguatedHeadingPath: headings.joined(separator: " / "),
            role: .prose,
            sourceRange: text.startIndex..<text.endIndex,
            text: text,
            anchor: String(text.prefix(32)),
            isCallout: false
        )
        add(chunk: chunk)
    }

    /// Keep the existing term frequencies. Only edits and removals need ordinal compaction.
    mutating func removeLectures(_ ids: Set<String>) {
        guard !ids.isEmpty else { return }
        var remap = [Int: Int]()
        var sections = Set<String>()
        for (i, p) in passages.enumerated() {
            if ids.contains(p.id) { sections.insert(p.sectionID) }
            else { remap[i] = remap.count }
        }
        func rebase(_ list: [Posting]) -> [Posting]? {
            let next = list.compactMap { item in
                remap[item.index].map { Posting(index: $0, count: item.count) }
            }
            return next.isEmpty ? nil : next
        }
        postings = postings.compactMapValues(rebase)
        aliasPostings = aliasPostings.compactMapValues(rebase)
        sectionStarts = sectionStarts.compactMap { remap[$0] }
        sectionChunks = sectionChunks.compactMapValues { indices in
            let next = indices.compactMap { remap[$0] }
            return next.isEmpty ? nil : next
        }
        childSections = childSections.compactMapValues { children in
            let next = children.filter { !sections.contains($0) }
            return next.isEmpty ? nil : next
        }
        for section in sections { sectionHeadingTokens[section] = nil }
        for id in ids { sizes[id] = nil; headingTerms[id] = nil; vocabulary[id] = nil }
        passages.removeAll { ids.contains($0.id) }
        lastManualSection = nil
    }

    mutating func add(chunk: MarkdownChunker.Chunk) {
        guard !chunk.text.isEmpty else { return }
        let useNorm = mode.usesStructuredChunks
        for heading in chunk.headings {
            headingTerms[chunk.lectureID, default: []].formUnion(Self.tokens(heading, normalizeMath: useNorm))
        }
        let words = Self.tokens(chunk.text, normalizeMath: useNorm)
        guard !words.isEmpty else { return }
        let aliases = mode.usesSynonyms ? Self.aliasTokens(for: chunk.text, tokenSet: Set(words)) : []
        let pIndex = passages.count
        recordTerms(words: words, aliases: aliases, passageIndex: pIndex, id: chunk.lectureID)

        if !chunk.headings.isEmpty && (passages.last?.id != chunk.lectureID || passages.last?.sectionID != chunk.sectionID) {
            sectionStarts.append(pIndex)
        }
        if sectionChunks[chunk.sectionID] == nil {
            if let parent = chunk.parentSectionID {
                childSections[parent, default: []].append(chunk.sectionID)
            }
            sectionHeadingTokens[chunk.sectionID] = chunk.headings.reduce(into: Set<String>()) {
                $0.formUnion(Self.tokens($1, normalizeMath: useNorm))
            }
        }
        sectionChunks[chunk.sectionID, default: []].append(pIndex)

        passages.append(Passage(
            id: chunk.lectureID,
            sectionID: chunk.sectionID,
            parentSectionID: chunk.parentSectionID,
            headingDepth: chunk.headingDepth,
            headings: chunk.headings,
            headingPath: chunk.disambiguatedHeadingPath,
            role: chunk.role,
            text: chunk.text,
            preview: chunk.preview,
            length: words.count,
            isCallout: chunk.isCallout
        ))
    }

    private mutating func recordTerms(words: [String], aliases: [String], passageIndex: Int, id: String) {
        var counts: [String: Int] = [:]
        for term in words { counts[term, default: 0] += 1 }
        for (term, count) in counts {
            postings[term, default: []].append(Posting(index: passageIndex, count: count))
        }
        if !aliases.isEmpty {
            var aCounts: [String: Int] = [:]
            for alias in aliases { aCounts[alias, default: 0] += 1 }
            for (alias, count) in aCounts {
                aliasPostings[alias, default: []].append(Posting(index: passageIndex, count: count))
            }
        }
        sizes[id, default: (0, 0)].length += words.count
        sizes[id, default: (0, 0)].count += 1
    }

    func retrieve(_ query: String, allowed: Set<String>, titles: [String: String] = [:], limit: Int = 8, perLectureLimit: Int = 2, similarities: [Float] = []) -> [Hit] {
        guard limit > 0, perLectureLimit > 0 else { return [] }
        let input = String(query.trimmingCharacters(in: .whitespacesAndNewlines).prefix(180))
        let forms = variants(input, allowed: allowed, titles: titles)
        var counts = [String:Int]()
        var seen = Set<Int>()
        var hits = [Hit]()
        for (offset, form) in forms.enumerated() {
            let batch = retrieveVariant(form, input: input, allowed: allowed, titles: titles, limit: limit,
                                        perLectureLimit: perLectureLimit, similarities: offset == 0 ? similarities : [])
            for hit in batch where seen.insert(hit.ordinal).inserted {
                if offset > 0 && counts[hit.id, default: 0] >= perLectureLimit { continue }
                counts[hit.id, default: 0] += 1
                hits.append(hit)
                if hits.count == limit { return hits }
            }
        }
        return hits
    }

    private func retrieveVariant(_ queryPrefix: String, input: String, allowed: Set<String>,
                                 titles: [String:String], limit: Int, perLectureLimit: Int,
                                 similarities: [Float]) -> [Hit] {
        let useNorm = mode.usesStructuredChunks
        let terms = Set(Self.tokens(queryPrefix, normalizeMath: useNorm))
        let repairs = queryPrefix == input ? Set<String>() : terms.subtracting(Self.tokens(input))
        let queryAliases = mode.usesSynonyms ? Set(Self.aliasTokens(for: queryPrefix, tokenSet: terms)) : Set<String>()
        guard (!terms.isEmpty || !queryAliases.isEmpty), !allowed.isEmpty, !passages.isEmpty, limit > 0 else { return [] }

        // Compute frequencies inside the selected scope, excluding later lessons even from IDF.
        let scope = allowed.compactMap { sizes[$0] }
        let n = Double(scope.reduce(0) { $0 + $1.count })
        guard n > 0 else { return [] }
        let mean = Double(scope.reduce(0) { $0 + $1.length }) / n
        func coverage(_ words: Set<String>) -> Double {
            guard !terms.isEmpty else { return 0 }
            return Double(terms.intersection(words).count) / Double(terms.count)
        }
        let lectureBoost = Dictionary(uniqueKeysWithValues: allowed.map { id in
            let breadth = coverage(headingTerms[id] ?? [])
            let title = coverage(Set(Self.tokens(titles[id] ?? "", normalizeMath: useNorm)))
            return (id, 2 * breadth * breadth + 0.35 * title)
        })

        var scores: [Int: Double] = [:]
        var overlaps: [Int: Int] = [:]
        var aliasOverlaps: [Int: Int] = [:]

        for term in terms.sorted() {
            guard let hits = postings[term] else { continue }
            let eligible = hits.filter { allowed.contains(passages[$0.index].id) }
            guard !eligible.isEmpty else { continue }
            let idf = log((n + 1) / (Double(eligible.count) + 0.5))
            for hit in eligible {
                let tf = Double(hit.count)
                let length = Double(passages[hit.index].length)
                scores[hit.index, default: 0] += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / mean))
                overlaps[hit.index, default: 0] += 1
            }
        }

        if mode.usesSynonyms {
            for alias in queryAliases.sorted() {
                guard let hits = aliasPostings[alias] else { continue }
                let eligible = hits.filter { allowed.contains(passages[$0.index].id) }
                guard !eligible.isEmpty else { continue }
                let idf = log((n + 1) / (Double(eligible.count) + 0.5))
                for hit in eligible {
                    let tf = Double(hit.count)
                    let length = Double(passages[hit.index].length)
                    // Original words take priority: aliases contribute 0.5x weight.
                    scores[hit.index, default: 0] += 0.5 * idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / mean))
                    aliasOverlaps[hit.index, default: 0] += 1
                }
            }
        }

        // A theorem may be named only in the heading, or a query may combine heading + subheading/body terms.
        // Promote the section's first passage for partial/full heading matches rather than every paragraph in the section.
        var headingMatches = Set<Int>()
        for i in sectionStarts where allowed.contains(passages[i].id) {
            let lastHeading = passages[i].headings.last ?? ""
            if !repairs.isEmpty && !repairs.isDisjoint(with: (sectionHeadingTokens[passages[i].sectionID] ?? [])
                .union(Self.tokens(titles[passages[i].id] ?? ""))) {
                scores[i, default: 0] += 3
                headingMatches.insert(i)
            } else if lastHeading.localizedCaseInsensitiveContains(queryPrefix) {
                scores[i, default: 0] += 3
                headingMatches.insert(i)
            } else if mode.usesStructuredChunks {
                let hTokens = sectionHeadingTokens[passages[i].sectionID] ?? []
                let hOverlap = hTokens.intersection(terms).count
                let hRatio = Double(hOverlap) / Double(max(1, terms.count))
                if (hOverlap >= min(2, terms.count) && hRatio >= 0.35) || (hOverlap >= 1 && !lastHeading.isEmpty && queryPrefix.localizedCaseInsensitiveContains(lastHeading)) {
                    scores[i, default: 0] += 1.5 * hRatio
                    headingMatches.insert(i)
                }
            }
        }

        let queryAsksHomework = queryPrefix.contains("作业") || queryPrefix.contains("提醒") || queryPrefix.contains("事项")

        var ranked: [(index: Int, score: Double)] = []
        for (i, score) in scores {
            let p = passages[i]
            let exact = p.text.localizedCaseInsensitiveContains(queryPrefix)
            let repaired = !repairs.isEmpty && (headingMatches.contains(i) ||
                !repairs.isDisjoint(with: Self.tokens(p.text)))
            if !repairs.isEmpty && !repaired && !exact { continue }
            let primaryOverlap = overlaps[i, default: 0]
            let aliasOverlap = aliasOverlaps[i, default: 0]

            if !mode.usesStructuredChunks {
                guard exact || headingMatches.contains(i) || primaryOverlap >= min(2, terms.count) else { continue }
            } else {
                let hTokens = sectionHeadingTokens[p.sectionID] ?? []
                let hOverlap = hTokens.intersection(terms).count
                let combinedOverlap = max(primaryOverlap, hOverlap) + min(primaryOverlap, hOverlap) / 2
                let effectiveWithAliases = combinedOverlap + 2 * aliasOverlap
                let hasStrongOverlap: Bool
                if terms.count <= 4 {
                    hasStrongOverlap = primaryOverlap >= min(2, terms.count) || combinedOverlap >= min(2, terms.count) || (aliasOverlap >= 1 && effectiveWithAliases >= 2)
                } else {
                    let ratio = Double(effectiveWithAliases) / Double(terms.count)
                    hasStrongOverlap = (primaryOverlap >= 3 && ratio >= 0.25) || (combinedOverlap >= 3 && primaryOverlap >= 1 && ratio >= 0.28) || (combinedOverlap >= 2 && ratio >= 0.30) || (aliasOverlap >= 1 && effectiveWithAliases >= 3 && ratio >= 0.28)
                }
                let fullHeadingHit = p.headings.last.map { !$0.isEmpty && queryPrefix.localizedCaseInsensitiveContains($0) } ?? false
                guard repaired || exact || (headingMatches.contains(i) && (fullHeadingHit || Double(combinedOverlap) / Double(max(1, terms.count)) >= 0.35)) || hasStrongOverlap else { continue }
            }

            // Relative depth works for notes beginning at ### as well as #.
            var boost = 1 + (lectureBoost[p.id] ?? 0)
            for (heading, weight) in zip(p.headings.reversed(), [1.2, 0.6, 0.3]) {
                boost += weight * coverage(Set(Self.tokens(heading, normalizeMath: useNorm)))
            }
            if mode.usesStructuredChunks && p.isCallout && !queryAsksHomework {
                boost *= 0.35
            }
            ranked.append((i, (score + (exact ? 6 : 0)) * boost))
        }
        ranked.sort { $0.score == $1.score ? $0.index < $1.index : $0.score > $1.score }

        var order = ranked.map(\.index)
        if similarities.count == passages.count && !similarities.isEmpty {
            let best = similarities.indices.filter {
                (-1.001...1.001).contains(similarities[$0]) && allowed.contains(passages[$0].id)
            }.sorted { similarities[$0] == similarities[$1] ? $0 < $1 : similarities[$0] > similarities[$1] }
            if !best.isEmpty {
                let dense = best.prefix(12).map { [Double($0), Double(similarities[$0])] }
                order = ReaderPolicy.shared.blend(queryPrefix, lexical: order, dense: dense)
            }
        }
        let normQuery = Self.normalizeMathExpressions(queryPrefix)
        var counts: [String: Int] = [:]
        var result: [Hit] = []
        for i in order {
            let p = passages[i]
            // Keep ordinary lecture diversity, but allow one corroborated
            // result through when a section would otherwise be hidden by its siblings.
            let supported = similarities.count == passages.count && similarities[i] >= 0.65 && similarities[i] <= 1.001
            let cap = supported && perLectureLimit == 2 ? 3 : perLectureLimit
            guard counts[p.id, default: 0] < cap else { continue }
            let center = p.text.range(of: queryPrefix, options: .caseInsensitive)?.lowerBound
                ?? p.text.range(of: normQuery, options: .caseInsensitive)?.lowerBound
                ?? terms.compactMap { p.text.range(of: $0, options: .caseInsensitive)?.lowerBound }.min()
                ?? p.text.startIndex
            let start = p.text.index(center, offsetBy: -30, limitedBy: p.text.startIndex) ?? p.text.startIndex
            let excerpt = p.preview ?? String(p.text[start...].prefix(120))
            let anchorStart = p.text.index(center, offsetBy: -8, limitedBy: p.text.startIndex) ?? p.text.startIndex
            let anchor = String(p.text[anchorStart...].prefix(32))
            let expanded = mode.usesStructuredChunks ? expandedContext(for: i) : p.text
            result.append(Hit(
                id: p.id,
                ordinal: i,
                heading: p.headings.last,
                headingPath: p.headingPath,
                sectionID: p.sectionID,
                excerpt: excerpt,
                anchor: anchor,
                matchedText: p.text,
                expandedText: expanded,
                isCallout: p.isCallout
            ))
            counts[p.id, default: 0] += 1
            if result.count == limit { break }
        }
        return result
    }

    /// Expands a matched sub-chunk on demand to include adjacent definitions, theorem conditions,
    /// or direct proof sub-sections within the same logical section without crossing into sibling sections.
    private func expandedContext(for hitIndex: Int, budget: Int = 950) -> String {
        let p = passages[hitIndex]
        var candidateIndices = sectionChunks[p.sectionID] ?? [hitIndex]

        // Include direct child proof/condition subsections (e.g. ### Theorem -> #### 证明).
        for childID in childSections[p.sectionID] ?? [] {
            guard let childIdxs = sectionChunks[childID], let first = childIdxs.first else { continue }
            let childRole = passages[first].role
            let childTitle = passages[first].headings.last ?? ""
            if childRole == .proof || childTitle.contains("证明") || childTitle.contains("条件") || childTitle.contains("推导") {
                candidateIndices.append(contentsOf: childIdxs)
            }
        }

        // If the hit itself is inside a child proof/condition subsection, include its parent theorem statement.
        if let parentID = p.parentSectionID,
           (p.role == .proof || (p.headings.last ?? "").contains("证明") || (p.headings.last ?? "").contains("条件")),
           let parentIdxs = sectionChunks[parentID] {
            candidateIndices = parentIdxs + candidateIndices
        }

        let ordered = Array(Set(candidateIndices)).sorted()
        guard let pos = ordered.firstIndex(of: hitIndex) else { return p.text }

        var chosen = Set<Int>([hitIndex])
        var usedChars = p.text.count

        // Always try to bring in definition/theorem statements in the same logical block first.
        for idx in ordered where idx != hitIndex {
            let role = passages[idx].role
            if role == .definition || role == .theorem {
                if usedChars + passages[idx].text.count <= budget + 250 {
                    chosen.insert(idx)
                    usedChars += passages[idx].text.count
                }
            }
        }

        // Radiate outward to include nearby complete blocks (conditions, formulas, proofs) within budget.
        var step = 1
        while step < ordered.count {
            var added = false
            for neighborPos in [pos + step, pos - step] where ordered.indices.contains(neighborPos) {
                let idx = ordered[neighborPos]
                if chosen.contains(idx) { continue }
                let len = passages[idx].text.count
                if usedChars + len <= budget {
                    chosen.insert(idx)
                    usedChars += len
                    added = true
                }
            }
            if !added && pos + step >= ordered.count && pos - step < 0 { break }
            if usedChars >= budget { break }
            step += 1
        }

        return chosen.sorted().map { passages[$0].text }.joined(separator: "\n")
    }
}
