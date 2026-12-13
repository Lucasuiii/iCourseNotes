import XCTest
@testable import ICourseNotes

final class CourseOrderTests: XCTestCase {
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
        _ = restored.save([], scope: "fall")
        XCTAssertEqual(restored.sorted(ids, scope: "fall", id: \.self), ids)
    }
}
