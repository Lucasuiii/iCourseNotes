import XCTest
@testable import ICourseNotes

final class SQContextTests: XCTestCase {
    func testSelectionDoesNotRequestDatabaseKey() throws {
        let access = try SQProvider.noteAccess(scope: "selection") {
            XCTFail("Selection-only chat should not access the database key")
            return nil
        }
        XCTAssertTrue(access.isEmpty)
        XCTAssertThrowsError(try SQProvider.noteAccess(scope: "note") { nil })
        let allowed = try SQProvider.noteAccess(scope: "course") { "synthetic" }
        XCTAssertEqual(allowed, ["DB_ENCRYPTION_KEY": "synthetic"])
    }
}
