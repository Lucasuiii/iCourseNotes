import XCTest
@testable import ICourseNotes

final class CourseOrderTests: XCTestCase {
    func testReorderAndRestore() throws {
        let ids = ["a", "b", "c"]
        var order = CourseOrder("bad")
        XCTAssertNil(CourseOrder.moving("other", to: "a", in: ids))
        let moved = try XCTUnwrap(CourseOrder.moving("a", to: "c", in: ids))
        XCTAssertEqual(moved, ["b", "c", "a"])
        XCTAssertEqual(CourseOrder.moving("a", to: "b", in: moved), ids)
        let raw = order.save(moved, scope: "fall")
        var restored = CourseOrder(raw)
        XCTAssertEqual(restored.sorted(["e","a","c","d"], scope: "fall", id: \.self), ["c","a","e","d"])
        XCTAssertEqual(restored.sorted(ids, scope: "spring", id: \.self), ids)
        _ = restored.save([], scope: "fall")
        XCTAssertEqual(restored.sorted(ids, scope: "fall", id: \.self), ids)
    }
}
