import XCTest
@testable import ICourseNotes

final class CourseOrderTests: XCTestCase {
    func testSharedSequenceAndExport() {
        func row(_ title: String, _ date: String, term: String = "2") -> NoteRow {
            NoteRow(subId: date, courseId: term + title, courseTitle: title, date: date, title: "",
                    source: .data, status: nil, figures: nil, emailed: false, term: term, termLabel: term)
        }
        let rows = [row("A", "10"), row("B", "12"), row("B", "11"), row("A", "01", term: "1")]
        var manual = CourseOrder("")
        _ = manual.save(["2|A", "2|B"], scope: "project|2")
        let sequence = CourseSequence(rows: rows, order: manual, workspace: "project")
        XCTAssertEqual(sequence.titles, ["A", "B"])
        XCTAssertEqual(sequence.exportRows(rows).map(\.date), ["10", "11", "12", "01"])
        XCTAssertEqual(sequence.sorted(["1A", "new2", "2B", "new1", "2A"]) {
            ($0 == "1A" ? "1" : "2", $0, "renamed")
        }, ["2A", "2B", "new2", "new1", "1A"])
        XCTAssertEqual(CourseSequence(rows: rows, order: manual, workspace: "other").titles, ["B", "A"])
        _ = manual.save([], scope: "project|2")
        XCTAssertEqual(CourseSequence(rows: rows, order: manual, workspace: "project").titles, ["B", "A"])
    }

    func testReorderAndRestore() throws {
        let ids = ["a", "b", "c"]
        var order = CourseOrder("bad")
        XCTAssertNil(CourseOrder.moving("other", to: "a", before: true, in: ids))
        let moved = try XCTUnwrap(CourseOrder.moving("a", to: "c", before: false, in: ids))
        XCTAssertEqual(moved, ["b", "c", "a"])
        XCTAssertEqual(CourseOrder.moving("a", to: "b", before: true, in: moved), ids)
        XCTAssertEqual(CourseOrder.moving("a", to: "c", before: true, in: ids), ["b","a","c"])
        XCTAssertEqual(CourseOrder.moving("c", to: "a", before: false, in: ids), ["a","c","b"])
        XCTAssertEqual(CourseOrder.moving("b", to: "a", before: false, in: ids), ids)
        let raw = order.save(moved, scope: "fall")
        var restored = CourseOrder(raw)
        XCTAssertEqual(restored.sorted(["e","a","c","d"], scope: "fall", id: \.self), ["c","a","e","d"])
        XCTAssertEqual(restored.sorted(ids, scope: "spring", id: \.self), ids)
        _ = restored.save(["c", "a", "c"], scope: "fall")
        XCTAssertEqual(restored.sorted(["e", "a", "c", "d"], scope: "fall", id: \.self), ["c", "a", "e", "d"])
        _ = restored.save([], scope: "fall")
        XCTAssertEqual(restored.sorted(ids, scope: "fall", id: \.self), ids)
    }
}
