import Foundation
#if canImport(Darwin)
import Darwin
#endif

private struct EvalInput: Decodable {
    let lectures: [Lecture]
    let questions: [Question]
    let mode: String?
    let candidateLimit: Int?
    let perLectureLimit: Int?

    struct Lecture: Decodable {
        let id: String
        let subId: String
        let courseId: String
        let courseTitle: String
        let date: String
        let title: String
        let term: String
        let termLabel: String
        let summary: String
    }

    struct Question: Decodable {
        let id: String
        let query: String
        let similarities: [Float]?
        let scope: Scope?
    }

    struct Scope: Decodable {
        let courseId: String?
        let term: String?
        let beforeDate: String?
    }
}

private struct EvalHit: Encodable {
    let lectureId: String
    let ordinal: Int
    let heading: String?
    let anchor: String?
    let excerpt: String?
    let matchedText: String?
    let expandedText: String?
}

private struct EvalQueryResult: Encodable {
    let id: String
    let latencyMs: Double
    let hits: [EvalHit]
}

private struct EvalOutput: Encodable {
    let mode: String
    let passageCount: Int
    let indexBuildMs: Double
    let peakRssBytes: UInt64
    let results: [EvalQueryResult]
    let passages: [PassageDump]
}

private struct PassageDump: Encodable {
    let path: [String]
    let ordinal: Int
    let lectureId: String
    let heading: String?
    let text: String
    let expandedText: String
}

private func currentPeakRSS() -> UInt64 {
    #if canImport(Darwin)
    var usage = rusage()
    if getrusage(RUSAGE_SELF, &usage) == 0 {
        return UInt64(max(0, usage.ru_maxrss))
    }
    #endif
    return 0
}

private func filterRows(_ rows: [NoteRow], scope: EvalInput.Scope?) -> [NoteRow] {
    rows.filter { row in
        if let cid = scope?.courseId, !cid.isEmpty, row.courseId != cid { return false }
        if let term = scope?.term, !term.isEmpty, row.term != term { return false }
        if let before = scope?.beforeDate, !before.isEmpty {
            if row.date.isEmpty || row.date >= before { return false }
        }
        return true
    }
}

@main
struct RetrievalEvalMain {
    static func main() {
        do {
    let raw = FileHandle.standardInput.readDataToEndOfFile()
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let input = try decoder.decode(EvalInput.self, from: raw)

    let corpus = NoteSearchCorpus(
        ok: true,
        entries: input.lectures.map { NoteSearchCorpus.Entry(id: $0.id, summary: $0.summary) },
        omitted: 0
    )
    let rows = input.lectures.map {
        NoteRow(
            subId: $0.subId,
            courseId: $0.courseId,
            courseTitle: $0.courseTitle,
            date: $0.date,
            title: $0.title,
            source: .data,
            status: "published",
            figures: nil,
            emailed: false,
            approved: false,
            term: $0.term,
            termLabel: $0.termLabel
        )
    }

    let mode = RetrievalMode(rawValue: input.mode ?? "") ?? .baselineBM25
    let t0 = DispatchTime.now().uptimeNanoseconds
    let index = NoteSearchIndex(corpus, mode: mode)
    let t1 = DispatchTime.now().uptimeNanoseconds
    let indexMs = Double(t1 - t0) / 1_000_000.0

    let limit = input.candidateLimit ?? 8
    let perLec = input.perLectureLimit ?? 2

    // Warm up once before timing queries.
    for q in input.questions {
        let scoped = filterRows(rows, scope: q.scope)
        _ = index.related(q.query, rows: scoped, limit: limit, perLectureLimit: perLec, similarities: q.similarities ?? [])
    }

    var results: [EvalQueryResult] = []
    results.reserveCapacity(input.questions.count)
    let repeats = 5
    for q in input.questions {
        let scoped = filterRows(rows, scope: q.scope)
        var lastHits: [NoteSearchResult] = []
        let qt0 = DispatchTime.now().uptimeNanoseconds
        for _ in 0..<repeats {
            lastHits = index.related(q.query, rows: scoped, limit: limit, perLectureLimit: perLec, similarities: q.similarities ?? [])
        }
        let qt1 = DispatchTime.now().uptimeNanoseconds
        let avgMs = Double(qt1 - qt0) / 1_000_000.0 / Double(repeats)
        let mapped = lastHits.map {
            EvalHit(
                lectureId: $0.row.id,
                ordinal: $0.ordinal,
                heading: $0.heading,
                anchor: $0.anchor,
                excerpt: $0.excerpt,
                matchedText: $0.matchedText,
                expandedText: $0.expandedText
            )
        }
        results.append(EvalQueryResult(id: q.id, latencyMs: avgMs, hits: mapped))
    }

    let output = EvalOutput(
        mode: input.mode ?? "baseline_bm25",
        passageCount: index.passageCount,
        indexBuildMs: indexMs,
        peakRssBytes: currentPeakRSS(),
        results: results,
        passages: index.dumpPassages().map {
            PassageDump(path: $0.headings, ordinal: $0.ordinal, lectureId: $0.id, heading: $0.headings.last, text: $0.text, expandedText: $0.expandedText)
        }
    )
    let encoder = JSONEncoder()
    encoder.keyEncodingStrategy = .convertToSnakeCase
    FileHandle.standardOutput.write(try encoder.encode(output))
        } catch {
            FileHandle.standardError.write(Data("Eval error: \(error)\n".utf8))
            exit(1)
        }
    }
}
