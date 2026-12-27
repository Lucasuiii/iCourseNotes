import XCTest
import WebKit
@testable import ICourseNotes

final class SQStreamRenderTests: XCTestCase {
    @MainActor
    func testLongConversationUpdates() async throws {
        guard ProcessInfo.processInfo.environment["ICOURSE_TEST_WEBKIT"] == "1" else {
            throw XCTSkip("Requires a macOS window session")
        }
        _ = NSApplication.shared
        let web = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().appending(path: "frontend/reader")
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let view = WKWebView(frame: CGRect(x: 0, y: 0, width: 380, height: 500), configuration: config)
        view.loadFileURL(web.appending(path: "chat.html"), allowingReadAccessTo: web)
        for _ in 0..<100 {
            try await Task.sleep(for: .milliseconds(50))
            if try await view.evaluateJavaScript("!!window.update") as? Bool == true { break }
        }
        _ = try await view.evaluateJavaScript("""
        window.sizes = [];
        // A detached WKWebView may suspend animation frames. Flush scrolling synchronously.
        window.requestAnimationFrame = f => f(performance.now());
        const render = window.update;
        window.update = (...args) => { sizes.push(new TextEncoder().encode(args[0]).length); render(...args); };
        true
        """)
        var rows = (0..<100).map { i in
            SQTurn(question: "Question \(i)", sources: [], model: "fixture",
                   answer: String(repeating: "reading ", count: 250), tools: ["tool"])
        }
        let coordinator = SQTranscript(turns: rows, busy: true) { _, _, _ in }.makeCoordinator()
        coordinator.ready = true
        coordinator.render(view)
        func waitForPage(_ condition: String) async throws {
            for _ in 0..<100 {
                if try await view.evaluateJavaScript(condition) as? Bool == true { return }
                try await Task.sleep(for: .milliseconds(30))
            }
            XCTFail("Timed out waiting for \(condition)")
        }
        try await waitForPage("scrollY > 0 && document.querySelectorAll('.turn').length === 100")
        _ = try await view.evaluateJavaScript("""
        document.querySelector('details').open = true;
        scrollTo(0, 240); dispatchEvent(new Event('scroll')); true
        """)
        try await waitForPage("scrollY === 240")
        for i in 1...10 {
            rows[99].answer = "chunk \(i)"
            coordinator.parent = SQTranscript(turns: rows, busy: i < 10) { _, _, _ in }
            coordinator.render(view)
        }
        try await waitForPage("sizes.length === 11")
        let sizes = try await view.evaluateJavaScript("sizes") as? [Int]
        let bytes = try XCTUnwrap(sizes)
        print("Transcript payload bytes: \(bytes)")
        XCTAssertEqual(bytes.count, 11)
        XCTAssertLessThan(bytes.dropFirst().max() ?? 0, 1000, "\(bytes)")
        let intact = try await view.evaluateJavaScript("""
        window.update({id:'previous-conversation', answer:'late reply'}, false);
        document.querySelectorAll('.turn').length === 100 && document.querySelector('details').open &&
        scrollY === 240 && document.querySelector('.turn:last-child').textContent.includes('chunk 10') &&
        !document.querySelector('.turn:last-child [data-action=retry]').disabled
        """)
        XCTAssertEqual(intact as? Bool, true)
        rows[0].favorite = true
        coordinator.parent = SQTranscript(turns: rows, busy: false) { _, _, _ in }
        coordinator.render(view)
        let favorite = try await view.evaluateJavaScript("!!document.querySelector('.turn:first-child .fav-on')")
        XCTAssertEqual(favorite as? Bool, true)
        coordinator.parent = SQTranscript(turns: [], busy: false) { _, _, _ in }
        coordinator.render(view)
        let count = try await view.evaluateJavaScript("document.querySelectorAll('.turn').length")
        XCTAssertEqual(count as? Int, 0)
    }
}
