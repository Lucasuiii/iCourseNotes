import XCTest
import AppKit
import WebKit
@testable import ICourseNotes

final class NativeReaderScrollTests: XCTestCase {
    func testPreferenceDefaultsOnAndCanBeToggled() {
        let suite = "io.github.lucasuiii.icoursenotes.tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        XCTAssertEqual(NativeReaderScroll.preferenceKey, "nativeReaderScroll")
        XCTAssertTrue(NativeReaderScroll.defaultEnabled)
        XCTAssertTrue(NativeReaderScroll.isEnabled(in: defaults))
        defaults.set(false, forKey: NativeReaderScroll.preferenceKey)
        XCTAssertFalse(NativeReaderScroll.isEnabled(in: defaults))
        defaults.set(true, forKey: NativeReaderScroll.preferenceKey)
        XCTAssertTrue(NativeReaderScroll.isEnabled(in: defaults))
    }

    func testContentHeightDeadbandPreventsLoops() {
        var core = ReaderScrollCore()
        core.viewportSize = CGSize(width: 900, height: 800)

        // Shorter than viewport stays floored at viewport height.
        XCTAssertFalse(core.applyContentHeight(500))
        XCTAssertEqual(core.documentHeight, 800)
        XCTAssertEqual(core.maxScrollY, 0)

        // Expanding past viewport updates document height.
        XCTAssertTrue(core.applyContentHeight(3000))
        XCTAssertEqual(core.documentHeight, 3000)
        XCTAssertEqual(core.maxScrollY, 2200)

        // Sub-pixel rounding oscillation must not trigger a resize loop.
        XCTAssertFalse(core.applyContentHeight(3000.2))
        XCTAssertFalse(core.applyContentHeight(2999.8))
        XCTAssertFalse(core.applyContentHeight(.nan))
        XCTAssertFalse(core.applyContentHeight(.infinity))
        XCTAssertEqual(core.documentHeight, 3000)

        // Real height change (e.g. expanding transcript fold or scaling font) is accepted.
        XCTAssertTrue(core.applyContentHeight(4200))
        XCTAssertEqual(core.documentHeight, 4200)

        // Shrinking content clamps current scroll position cleanly.
        core.scrollY = 3100
        XCTAssertTrue(core.applyContentHeight(1500))
        XCTAssertEqual(core.scrollY, 700)
    }

    func testViewportSyncCoalescingAndReset() {
        var core = ReaderScrollCore()
        XCTAssertTrue(core.shouldSendViewport(width: 900, height: 700, top: 0))
        core.recordSentViewport(width: 900, height: 700, top: 0)

        XCTAssertFalse(core.shouldSendViewport(width: 900.4, height: 700.2, top: 0.3))
        XCTAssertTrue(core.shouldSendViewport(width: 902, height: 700, top: 0))
        XCTAssertTrue(core.shouldSendViewport(width: 900, height: 700, top: 120))
        XCTAssertFalse(core.shouldSendViewport(width: .nan, height: 700, top: 0))

        core.resetViewportSyncCache()
        XCTAssertTrue(core.shouldSendViewport(width: 900, height: 700, top: 0))
    }

    func testWheelAxisLockingAndRouting() {
        var core = ReaderScrollCore()
        core.scrollableOverlayRects = [CGRect(x: 100, y: 200, width: 320, height: 240)]

        // Axis locks cleanly on first meaningful delta.
        let horiz = ReaderScrollCore.wheelAxis(deltaX: -12, deltaY: 3, current: .undecided)
        XCTAssertEqual(horiz, .horizontal)
        XCTAssertEqual(ReaderScrollCore.wheelAxis(deltaX: 1, deltaY: 40, current: horiz), .horizontal)

        let vert = ReaderScrollCore.wheelAxis(deltaX: 2, deltaY: -15, current: .undecided)
        XCTAssertEqual(vert, .vertical)
        XCTAssertEqual(ReaderScrollCore.wheelAxis(deltaX: 0.02, deltaY: 0.01, current: .undecided), .undecided)

        // Vertical over prose goes to outer NSScrollView.
        XCTAssertEqual(core.routeWheel(locationInWebView: CGPoint(x: 50, y: 50), axis: .vertical, inScrollableToc: false), .outerScrollView)
        // Horizontal swipe (e.g. wide formula / table / code) stays in WebKit.
        XCTAssertEqual(core.routeWheel(locationInWebView: CGPoint(x: 50, y: 50), axis: .horizontal, inScrollableToc: false), .webView)
        // Scroll inside related popover stays in WebKit.
        XCTAssertEqual(core.routeWheel(locationInWebView: CGPoint(x: 150, y: 260), axis: .vertical, inScrollableToc: false), .webView)
        // Scroll inside overflowing native TOC stays in TOC.
        XCTAssertEqual(core.routeWheel(locationInWebView: CGPoint(x: 50, y: 50), axis: .vertical, inScrollableToc: true), .tocScrollView)
        // Open modal (annotation dialog / zoomed figure lightbox) keeps wheel in WebKit.
        core.modalOpen = true
        XCTAssertEqual(core.routeWheel(locationInWebView: CGPoint(x: 50, y: 50), axis: .vertical, inScrollableToc: false), .webView)
    }

    func testTocJumpPlanThresholdsAndReduceMotion() {
        var core = ReaderScrollCore()
        core.viewportSize = CGSize(width: 1000, height: 800)
        core.applyContentHeight(8000)
        core.readerTop = 56
        core.scrollY = 0

        let near = ReaderHeadingMetric(index: 0, id: "sec-near", heading: "近", label: "近", level: 2, top: 1680)
        let nearPlan = core.tocJumpPlan(for: near, reduceMotion: false)
        XCTAssertNil(nearPlan.preJumpY)
        XCTAssertEqual(nearPlan.targetY, 1600)
        XCTAssertTrue(nearPlan.animated)

        let far = ReaderHeadingMetric(index: 1, id: "sec-far", heading: "远", label: "远", level: 2, top: 5080)
        let farDownPlan = core.tocJumpPlan(for: far, reduceMotion: false)
        XCTAssertEqual(farDownPlan.targetY, 5000)
        XCTAssertEqual(farDownPlan.preJumpY, 4280)
        XCTAssertTrue(farDownPlan.animated)

        core.scrollY = 5000
        let farUpPlan = core.tocJumpPlan(for: near, reduceMotion: false)
        XCTAssertEqual(farUpPlan.targetY, 1600)
        XCTAssertEqual(farUpPlan.preJumpY, 2320)
        XCTAssertTrue(farUpPlan.animated)

        let reducedPlan = core.tocJumpPlan(for: far, reduceMotion: true)
        XCTAssertNil(reducedPlan.preJumpY)
        XCTAssertEqual(reducedPlan.targetY, 5000)
        XCTAssertFalse(reducedPlan.animated)
    }

    func testProgressHeadingAndPositionRoundTrip() throws {
        var core = ReaderScrollCore()
        core.viewportSize = CGSize(width: 1000, height: 800)
        let heads = [
            ReaderHeadingMetric(index: 0, id: "sec-0", heading: "1 引言", label: "1 引言", level: 2, top: 100),
            ReaderHeadingMetric(index: 1, id: "sec-1", heading: "2 定理", label: "2 定理", level: 3, top: 1000),
            ReaderHeadingMetric(index: 2, id: "sec-2", heading: "2.1 证明细节", label: "2.1 证明细节", level: 4, top: 1300),
            ReaderHeadingMetric(index: 3, id: "sec-3", heading: "3 总结", label: "3 总结", level: 2, top: 2100)
        ]
        core.applyMetrics(ReaderScrollMetrics(
            contentHeight: 2800,
            viewportWidth: 1000,
            readerTop: 0,
            showOutline: true,
            drawer: false,
            tocFrame: ReaderTocFrame(x: 760, width: 200),
            headings: heads
        ))

        XCTAssertTrue(core.hasDeepHeadings())
        XCTAssertEqual(core.visibleHeadings(expanded: false).map(\.id), ["sec-0", "sec-1", "sec-3"])
        XCTAssertEqual(core.visibleHeadings(expanded: true).map(\.id), ["sec-0", "sec-1", "sec-2", "sec-3"])

        core.scrollY = 0
        XCTAssertEqual(core.progressFraction, 0)
        XCTAssertFalse(core.showProgressBar)

        core.scrollY = 1200
        XCTAssertTrue(core.showProgressBar)
        XCTAssertEqual(core.progressFraction, 0.6, accuracy: 0.0001)
        // Active heading in shallow mode skips level-4 heading; expanded mode selects it.
        XCTAssertEqual(core.activeHeadingID(expanded: false), "sec-1")
        XCTAssertEqual(core.activeHeadingID(expanded: true), "sec-2")

        // Jump target matches scroll-margin-top (readerTop + 24) and clamps at maxScrollY.
        XCTAssertEqual(core.targetY(for: heads[1]), 976)
        XCTAssertEqual(core.targetY(for: heads[3]), 2000)

        // Position matches reader.js `line = scrollY + readerTop + 62`.
        core.scrollY = 1260
        let pos = core.currentPosition()
        XCTAssertEqual(pos.index, 2)
        XCTAssertEqual(pos.heading, "2.1 证明细节")
        XCTAssertEqual(pos.offset, 22, accuracy: 0.0001)
        XCTAssertEqual(pos.fraction, 1260.0 / 2000.0, accuracy: 0.0001)

        // Round-trips cleanly with existing ReaderPosition storage schema.
        let encoded = try JSONEncoder().encode(pos)
        let decoded = try JSONDecoder().decode(ReaderPosition.self, from: encoded)
        XCTAssertEqual(decoded, pos)
    }

    func testRestorationSequenceCancellation() {
        var core = ReaderScrollCore()
        XCTAssertTrue(core.shouldAcceptScroll(restoreSeq: 1))
        XCTAssertTrue(core.cancelActiveRestoration()) // active restore gets cancelled once
        XCTAssertFalse(core.cancelActiveRestoration()) // second call is a no-op (prevents redundant IPC)

        // Stale async retry from the cancelled restoration must be dropped.
        XCTAssertFalse(core.shouldAcceptScroll(restoreSeq: 1))
        // Direct user/programmatic action (nil restoreSeq) always works.
        XCTAssertTrue(core.shouldAcceptScroll(restoreSeq: nil))
        // A newer restoration request is accepted.
        XCTAssertTrue(core.shouldAcceptScroll(restoreSeq: 2))

        core.beginNewDocument()
        XCTAssertEqual(core.latestRestoreSeq, 0)
        XCTAssertEqual(core.cancelledRestoreSeq, 0)
        XCTAssertTrue(core.headings.isEmpty)
        XCTAssertFalse(core.tocDrawerOpen)
    }

    func testMetricsParseValidationAndDrawerReset() {
        XCTAssertNil(ReaderScrollMetrics.parse(["contentHeight": -10]))
        XCTAssertNil(ReaderScrollMetrics.parse(["contentHeight": Double.nan]))
        XCTAssertNil(ReaderScrollMetrics.parse([:]))

        let rawBody: [String: Any] = [
            "contentHeight": 2400.0,
            "viewportWidth": 1100.0,
            "readerTop": 8.0,
            "showOutline": true,
            "drawer": true,
            "headings": [
                ["index": 0, "id": "sec-0", "heading": "概述", "label": "", "level": 2, "top": 80.0],
                ["index": 1, "id": "bad", "heading": "无效", "level": 2, "top": Double.infinity]
            ] as [[String: Any]]
        ]
        let parsed = ReaderScrollMetrics.parse(rawBody)
        XCTAssertNotNil(parsed)
        XCTAssertEqual(parsed?.headings.count, 1)
        XCTAssertEqual(parsed?.headings.first?.label, "概述")

        var core = ReaderScrollCore()
        core.applyMetrics(parsed!)
        core.tocDrawerOpen = true
        // Closing outline clears drawer state.
        core.applyMetrics(ReaderScrollMetrics(
            contentHeight: 2400,
            viewportWidth: 1100,
            readerTop: 8,
            showOutline: false,
            drawer: false,
            tocFrame: nil,
            headings: []
        ))
        XCTAssertFalse(core.tocDrawerOpen)
    }

    func testSelectionAutoscrollDelta() {
        let vh = 800.0
        let dt = 1.0 / 60.0

        // Inside the safe middle band: no scrolling.
        XCTAssertEqual(ReaderScrollCore.selectionAutoscrollDelta(visibleY: 400, viewportHeight: vh, deltaTime: dt), 0)
        XCTAssertEqual(ReaderScrollCore.selectionAutoscrollDelta(visibleY: 36, viewportHeight: vh, deltaTime: dt), 0)
        XCTAssertEqual(ReaderScrollCore.selectionAutoscrollDelta(visibleY: 764, viewportHeight: vh, deltaTime: dt), 0)

        // Bottom edge band scrolls down smoothly and accelerates toward and past the edge.
        let nearBottom = ReaderScrollCore.selectionAutoscrollDelta(visibleY: 780, viewportHeight: vh, deltaTime: dt)
        let atBottom = ReaderScrollCore.selectionAutoscrollDelta(visibleY: 800, viewportHeight: vh, deltaTime: dt)
        let pastBottom = ReaderScrollCore.selectionAutoscrollDelta(visibleY: 850, viewportHeight: vh, deltaTime: dt)
        XCTAssertGreaterThan(nearBottom, 0)
        XCTAssertGreaterThan(atBottom, nearBottom)
        XCTAssertGreaterThan(pastBottom, atBottom)

        // Top edge band is symmetric and scrolls up.
        XCTAssertEqual(
            ReaderScrollCore.selectionAutoscrollDelta(visibleY: 20, viewportHeight: vh, deltaTime: dt),
            -nearBottom,
            accuracy: 0.0001
        )
        XCTAssertEqual(
            ReaderScrollCore.selectionAutoscrollDelta(visibleY: 0, viewportHeight: vh, deltaTime: dt),
            -atBottom,
            accuracy: 0.0001
        )

        // Far outside viewport caps at maxSpeed * clamped dt (0.05s).
        let capped = ReaderScrollCore.selectionAutoscrollDelta(visibleY: 5000, viewportHeight: vh, deltaTime: 1.0)
        XCTAssertEqual(capped, ReaderScrollCore.selectionAutoscrollMaxSpeed * 0.05, accuracy: 0.0001)

        // Invalid inputs produce zero.
        XCTAssertEqual(ReaderScrollCore.selectionAutoscrollDelta(visibleY: .nan, viewportHeight: vh, deltaTime: dt), 0)
        XCTAssertEqual(ReaderScrollCore.selectionAutoscrollDelta(visibleY: 900, viewportHeight: 0, deltaTime: dt), 0)
        XCTAssertEqual(ReaderScrollCore.selectionAutoscrollDelta(visibleY: 900, viewportHeight: vh, deltaTime: 0), 0)

        // Tiny viewport shrinks edge inset to 25% of height so the middle remains usable.
        XCTAssertEqual(ReaderScrollCore.selectionAutoscrollDelta(visibleY: 40, viewportHeight: 80, deltaTime: dt), 0)
        XCTAssertGreaterThan(ReaderScrollCore.selectionAutoscrollDelta(visibleY: 70, viewportHeight: 80, deltaTime: dt), 0)
    }

    @MainActor
    func testWebKitNativeScrollSmoke() async throws {
        guard ProcessInfo.processInfo.environment["ICOURSE_TEST_WEBKIT"] == "1" else {
            throw XCTSkip("Requires a macOS window session")
        }
        _ = NSApplication.shared
        let repo = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let readerDir = repo.appending(path: "frontend/reader")

        final class Handler: NSObject, WKScriptMessageHandler {
            var onMessage: (([String: Any]) -> Void)?
            func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
                if let body = message.body as? [String: Any] { onMessage?(body) }
            }
        }

        let handler = Handler()
        let config = WKWebViewConfiguration()
        config.userContentController.add(handler, name: "ics")
        config.websiteDataStore = .nonPersistent()

        let container = NativeReaderScrollContainer(configuration: config)
        container.frame = NSRect(x: 0, y: 0, width: 1000, height: 640)
        let window = NSWindow(contentRect: container.frame, styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = container
        container.layoutSubtreeIfNeeded()
        window.setFrameOrigin(NSPoint(x: -10000, y: -10000))
        defer {
            container.teardown()
            config.userContentController.removeScriptMessageHandler(forName: "ics")
            window.close()
        }

        let ready = expectation(description: "reader ready")
        let metricsReceived = expectation(description: "native metrics received")
        var fulfilledMetrics = false
        handler.onMessage = { [weak container] body in
            guard let type = body["type"] as? String else { return }
            if type == "ready" {
                container?.webView.evaluateJavaScript("ICSApp.enableNativeScroll(true)")
                container?.syncViewportIfDirty()
                ready.fulfill()
            } else if type == "nativeMetrics", let metrics = ReaderScrollMetrics.parse(body) {
                container?.applyMetrics(metrics)
                if metrics.contentHeight > 800, !metrics.headings.isEmpty, !fulfilledMetrics {
                    fulfilledMetrics = true
                    metricsReceived.fulfill()
                }
            } else if type == "nativeScrollTo", let y = (body["y"] as? NSNumber)?.doubleValue {
                let h = (body["contentHeight"] as? NSNumber)?.doubleValue
                container?.scrollTo(y: y, contentHeight: h, animated: false, restoreSeq: (body["restoreSeq"] as? NSNumber)?.intValue)
            }
        }

        container.webView.loadFileURL(readerDir.appending(path: "reader.html"), allowingReadAccessTo: readerDir)
        await fulfillment(of: [ready], timeout: 10)

        let bodyParagraphs = (0..<40).map { "## 第 \($0) 节\n\n这里是一段用于测试原生滚动高度与公式 $x^2 + \($0)$ 的课程笔记内容。\n" }.joined(separator: "\n")
        let payloadData = try JSONSerialization.data(withJSONObject: [
            "course_title": "Test",
            "date": "2026-12-22",
            "title": "Native Scroll Fixture",
            "summary": bodyParagraphs
        ])
        let payloadJSON = String(decoding: payloadData, as: UTF8.self)
        _ = try await container.webView.evaluateJavaScript("ICSApp.load(\(payloadJSON), {readerID:'fixture', allAnnotations:[], relatedLookup:false})")
        await fulfillment(of: [metricsReceived], timeout: 10)

        let position = await ReaderScrollSession.switchPosition(in: container.webView)
        XCTAssertNotNil(position)
        _ = try await container.webView.evaluateJavaScript("document.querySelector('.ics-ann-dialog').showModal(); true")
        let blocked = await ReaderScrollSession.switchPosition(in: container.webView)
        XCTAssertNil(blocked, "Rebuilding the reader must not discard an open annotation editor")
        _ = try await container.webView.evaluateJavaScript("document.querySelector('.ics-ann-dialog').close(); true")
        let resumed = await ReaderScrollSession.switchPosition(in: container.webView)
        XCTAssertNotNil(resumed)

        XCTAssertGreaterThan(container.core.documentHeight, 640)
        XCTAssertGreaterThan(container.core.maxScrollY, 0)
        container.scrollTo(y: container.core.maxScrollY / 2, animated: false, restoreSeq: nil)
        XCTAssertEqual(container.core.progressFraction, 0.5, accuracy: 0.05)
    }
}
