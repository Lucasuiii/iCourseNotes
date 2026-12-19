import XCTest
import PDFKit
@testable import ICourseNotes

final class CourseMaterialsTests: XCTestCase {
    private var root: URL!
    private var shelf: MaterialShelf!

    override func setUpWithError() throws {
        root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        shelf = MaterialShelf(root: root, scope: "one", course: "42")
    }
    override func tearDownWithError() throws { try FileManager.default.removeItem(at: root) }

    func testPathIsVerifiedAndNeverDeleted() throws {
        let file = root.appending(path: "source.md")
        try Data("讲义".utf8).write(to: file)
        let ref = try shelf.importFile(file, copy: false)
        XCTAssertEqual(ref.reference, file)
        XCTAssertThrowsError(try shelf.importFile(file, copy: true))
        XCTAssertTrue(try MaterialShelf(root: root, scope: "one", course: "43").load().isEmpty)
        XCTAssertTrue(try MaterialShelf(root: root, scope: "two", course: "42").load().isEmpty)
        let moved = root.appending(path: "moved.md")
        try FileManager.default.moveItem(at: file, to: moved)
        try shelf.relink(ref, to: moved)
        let linked = try XCTUnwrap(shelf.load().first)
        XCTAssertEqual(linked.reference, moved)
        try Data("changed".utf8).write(to: file)
        XCTAssertThrowsError(try shelf.relink(linked, to: file))
        XCTAssertThrowsError(try shelf.verified(ref))
        try shelf.remove(linked)
        XCTAssertTrue(FileManager.default.fileExists(atPath: moved.path))
    }

    func testScannedCopyOffsetsAndPayload() throws {
        let file = root.appending(path: "scan.pdf")
        let doc = PDFDocument()
        for n in 0..<5 {
            let image = NSImage(size: NSSize(width: 45, height: 70), flipped: false) { rect in
                (n == 2 ? NSColor.red : NSColor.blue).setFill()
                rect.fill()
                return true
            }
            doc.insert(try XCTUnwrap(PDFPage(image: image)), at: n)
        }
        XCTAssertTrue(doc.write(to: file))
        var copy = try shelf.importFile(file, copy: true)
        try FileManager.default.removeItem(at: file)
        copy.offset = 2
        try shelf.save([copy])
        XCTAssertEqual(try copy.numbers("3, 1–2、2"), [1,2,3])
        for invalid in ["", "0", "4", "3-2", "1,,2", "1--2", "-1", "1-99999999"] {
            XCTAssertThrowsError(try copy.numbers(invalid))
        }
        let request = try shelf.request([copy.id:"1,3"], model: "gemini-4-hydrogen-medium", instructions: "")
        XCTAssertEqual(request.pages.map(\.number), [1,3])
        let bitmap = try XCTUnwrap(NSBitmapImageRep(data: request.pages[0].data))
        let color = try XCTUnwrap(bitmap.colorAt(x: bitmap.pixelsWide/2, y: bitmap.pixelsHigh/2)?.usingColorSpace(.deviceRGB))
        XCTAssertGreaterThan(color.redComponent, 0.8)
        XCTAssertFalse(String(decoding: try JSONEncoder().encode(request), as: UTF8.self).contains(file.path))
        try shelf.remove(copy)
        XCTAssertFalse(FileManager.default.fileExists(atPath: shelf.url(copy).path))
    }
}

extension CourseMaterialsTests {
    func testDroppedDirectoryWithoutTrailingSlashReferencesFiles() throws {
        let dir = root.appending(path: "lecture")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let file = dir.appending(path: "one.md")
        try Data("example".utf8).write(to: file)
        let batch = shelf.importSelection([URL(fileURLWithPath: dir.path, isDirectory: false)], copy: false)
        XCTAssertEqual(batch.added.count, 1)
        XCTAssertEqual(batch.added.first?.reference?.resolvingSymlinksInPath().path, file.resolvingSymlinksInPath().path)
        XCTAssertEqual(shelf.importSelection([file], copy: false).duplicates, 1)
    }

    func testFolder() throws {
        let input = root.appending(path: "lecture", directoryHint: .isDirectory)
        let child = input.appending(path: "sub")
        try FileManager.default.createDirectory(at: child, withIntermediateDirectories: true)
        for name in ["10.md", "2.TXT", ".secret.txt", "ignore.jpg", "broken.pdf", "sub/notes.md"] {
            try Data(name.utf8).write(to: input.appending(path: name))
        }
        let batch = shelf.importSelection([input], copy: true)
        XCTAssertEqual(batch.added.map(\.name), ["2", "10", "notes"])
        XCTAssertEqual(batch.failures.count, 1)
        XCTAssertEqual(shelf.importSelection([input], copy: false).duplicates, 3)
        XCTAssertEqual(try shelf.load().count, 3)
    }

    func testLectureFixture() throws {
        guard let path = ProcessInfo.processInfo.environment["ICOURSE_LECTURE_FIXTURE"] else { return }
        let input = URL(fileURLWithPath: path, isDirectory: true)
        let batch = shelf.importSelection([input], copy: false)
        XCTAssertEqual(batch.added.count, 13)
        XCTAssertTrue(batch.failures.isEmpty)
        XCTAssertEqual(shelf.importSelection([input], copy: true).duplicates, 13)
        let first = try XCTUnwrap(batch.added.first)
        let request = try shelf.request([first.id: "1"], model: "api", instructions: "", textOnly: true)
        let page = try XCTUnwrap(request.pages.first)
        XCTAssertTrue(page.text)
        XCTAssertFalse(try XCTUnwrap(String(data: page.data, encoding: .utf8)).isEmpty)
        for item in batch.added { XCTAssertGreaterThan(try shelf.verified(item).count, 0) }
    }

    func testModelFamily() {
        let model = AgyModel(id: "gemini-helium-medium", label: "Gemini Helium (Medium)")
        XCTAssertEqual(model.family, "gemini-helium")
        XCTAssertEqual(model.title, "Gemini Helium")
        XCTAssertEqual(model.effort, .medium)
    }
}
