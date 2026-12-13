import XCTest
@testable import ICourseNotes

final class AnnotationReviewTests: XCTestCase {
    func testLegacyAndIndependentReviewFields() throws {
        let json = #"""
        [
          {"id":"ann_a","lecture_key":"77","kind":"highlight","quote":"原文","tag":"需要重做"},
          {"id":"ann_b","lecture_key":"77","kind":"highlight","quote":"摘录","tag":"考试重点"},
          {"id":"ann_c","lecture_key":"77","kind":"formula","quote":"x","tag":"已掌握","priority":2,"labels":["证明","易错"],"links":["ann_b"]}
        ]
        """#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let records = try decoder.decode([NoteAnnotation].self, from: Data(json.utf8))
        XCTAssertTrue(records[0].pending)
        XCTAssertEqual(records[1].level, 1)
        XCTAssertEqual(records[2].links, ["ann_b"])
        XCTAssertEqual(records[2].displayTag, "★★ 核心 · 已掌握 · #证明 · #易错")
        let saved = NoteAnnotation.encodeSnakeCase(records)
        XCTAssertEqual(try decoder.decode([NoteAnnotation].self, from: Data(saved.utf8)), records)
        XCTAssertTrue(MarkdownExporter.renderSummaryMarkdown(records).contains(records[2].displayTag))
    }
}
