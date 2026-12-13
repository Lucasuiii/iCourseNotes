import Foundation
import XCTest
@testable import ICourseNotes

final class RetrievalEvalTests: XCTestCase {
    private struct Fixture: Decodable {
        let schemaVersion: Int
        let status: String
        let lectures: [Lecture]
        let questions: [Question]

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
            let split: String
            let conceptGroup: String
            let category: String
            let query: String
            let scope: Scope?
            let expectedTargets: [Target]
        }

        struct Scope: Decodable {
            let courseId: String?
            let term: String?
            let beforeDate: String?
        }

        struct Target: Decodable {
            let lectureId: String
            let headingPath: [String]
            let evidenceSubstrings: [String]
            let requiredContextSubstrings: [String]?
        }
    }

    private func loadFixture() throws -> Fixture {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures")
            .appendingPathComponent("rag_eval_synthetic.json")
        let data = try Data(contentsOf: url)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(Fixture.self, from: data)
    }

    func testSyntheticDatasetIntegrityAndConceptSplit() throws {
        let fixture = try loadFixture()
        XCTAssertEqual(fixture.lectures.count, 14)
        XCTAssertEqual(fixture.questions.count, 42)
        let byID = Dictionary(uniqueKeysWithValues: fixture.lectures.map { ($0.id, $0) })

        let devGroups = Set(fixture.questions.filter { $0.split == "dev" }.map(\.conceptGroup))
        let holdoutGroups = Set(fixture.questions.filter { $0.split == "holdout" }.map(\.conceptGroup))
        XCTAssertTrue(devGroups.isDisjoint(with: holdoutGroups))

        let answered = fixture.questions.filter { !$0.expectedTargets.isEmpty }
        let unanswered = fixture.questions.filter { $0.expectedTargets.isEmpty }
        XCTAssertGreaterThanOrEqual(answered.count, 30)
        XCTAssertGreaterThanOrEqual(unanswered.count, 5)

        for q in answered {
            for target in q.expectedTargets {
                let summary = try XCTUnwrap(byID[target.lectureId]?.summary, "Missing lecture \(target.lectureId)")
                for sub in target.evidenceSubstrings + (target.requiredContextSubstrings ?? []) {
                    XCTAssertTrue(summary.contains(sub), "Missing substring \(sub) in \(target.lectureId) for \(q.id)")
                }
            }
        }
    }

    func testBaselineRetrievalEntryPointRunsEndToEnd() throws {
        let fixture = try loadFixture()
        let corpus = NoteSearchCorpus(
            ok: true,
            entries: fixture.lectures.map { .init(id: $0.id, summary: $0.summary) },
            omitted: 0
        )
        let rows = fixture.lectures.map {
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
        let index = NoteSearchIndex(corpus)
        let uiHits = index.related("一致可积", rows: rows)
        XCTAssertEqual(uiHits.first?.row.id, "d900109")
        let exactHits = index.search("一致可积", rows: rows)
        XCTAssertTrue(exactHits.contains { $0.row.id == "d900109" })
    }
}
