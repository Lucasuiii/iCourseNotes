import Foundation

enum NativeReaderScroll {
    static let preferenceKey = "nativeReaderScroll"
    static let defaultEnabled = true

    static func isEnabled(in defaults: UserDefaults = .standard) -> Bool {
        defaults.object(forKey: preferenceKey) as? Bool ?? defaultEnabled
    }
}

struct ReaderHeadingMetric: Codable, Equatable, Sendable {
    let index: Int
    let id: String
    let heading: String
    let label: String
    let level: Int
    let top: Double
}

struct ReaderTocFrame: Equatable, Sendable {
    let x: Double
    let width: Double
}

struct ReaderScrollMetrics: Equatable, Sendable {
    let contentHeight: Double
    let viewportWidth: Double
    let readerTop: Double
    let showOutline: Bool
    let drawer: Bool
    let tocFrame: ReaderTocFrame?
    let headings: [ReaderHeadingMetric]

    static func parse(_ body: [String: Any]) -> ReaderScrollMetrics? {
        guard let rawHeight = (body["contentHeight"] as? NSNumber)?.doubleValue,
              rawHeight.isFinite, rawHeight >= 0 else { return nil }
        let vw = (body["viewportWidth"] as? NSNumber)?.doubleValue ?? 0
        let readerTop = (body["readerTop"] as? NSNumber)?.doubleValue ?? 0
        let showOutline = body["showOutline"] as? Bool ?? false
        let drawer = body["drawer"] as? Bool ?? false
        var tocFrame: ReaderTocFrame?
        if let rawFrame = body["tocFrame"] as? [String: Any],
           let x = (rawFrame["x"] as? NSNumber)?.doubleValue,
           let w = (rawFrame["width"] as? NSNumber)?.doubleValue,
           x.isFinite, w.isFinite, w > 0 {
            tocFrame = ReaderTocFrame(x: x, width: w)
        }
        var headings: [ReaderHeadingMetric] = []
        if let rawHeads = body["headings"] as? [[String: Any]] {
            headings.reserveCapacity(rawHeads.count)
            for item in rawHeads {
                guard let idx = (item["index"] as? NSNumber)?.intValue,
                      let id = item["id"] as? String,
                      let heading = item["heading"] as? String,
                      let level = (item["level"] as? NSNumber)?.intValue,
                      let top = (item["top"] as? NSNumber)?.doubleValue,
                      top.isFinite else { continue }
                let label = (item["label"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? heading
                headings.append(ReaderHeadingMetric(
                    index: idx,
                    id: id,
                    heading: String(heading.prefix(500)),
                    label: String(label.prefix(200)),
                    level: level,
                    top: top
                ))
            }
        }
        return ReaderScrollMetrics(
            contentHeight: rawHeight,
            viewportWidth: vw.isFinite ? max(0, vw) : 0,
            readerTop: readerTop.isFinite ? max(0, readerTop) : 0,
            showOutline: showOutline,
            drawer: drawer,
            tocFrame: tocFrame,
            headings: headings
        )
    }
}

enum ReaderWheelGestureAxis: Equatable, Sendable {
    case undecided
    case horizontal
    case vertical
}

enum ReaderWheelTarget: Equatable, Sendable {
    case outerScrollView
    case webView
    case tocScrollView
}

/// Pure, deterministic state machine backing the macOS NSScrollView wrapper prototype.
/// All height-loop guards, wheel routing, restoration cancellation, progress and position math live here.
struct ReaderScrollCore: Equatable, Sendable {
    var contentHeight: Double = 0
    var viewportSize: CGSize = .zero
    var scrollY: Double = 0
    var readerTop: Double = 0
    var showOutline: Bool = false
    var drawer: Bool = false
    var tocFrame: ReaderTocFrame?
    var tocDrawerOpen: Bool = false
    var headings: [ReaderHeadingMetric] = []
    var modalOpen: Bool = false
    var scrollableOverlayRects: [CGRect] = []

    private var hasSentViewport = false
    private var lastSentWidth: Double = 0
    private var lastSentHeight: Double = 0
    private var lastSentTop: Double = 0

    var latestRestoreSeq: Int = 0
    var cancelledRestoreSeq: Int = 0

    var maxScrollY: Double {
        max(0, documentHeight - max(0, Double(viewportSize.height)))
    }

    var documentHeight: Double {
        max(max(0, Double(viewportSize.height)), ceil(max(0, contentHeight)))
    }

    var progressFraction: Double {
        let maxY = maxScrollY
        guard maxY > 0 else { return 0 }
        return min(1, max(0, scrollY / maxY))
    }

    var showProgressBar: Bool {
        scrollY > 12 && progressFraction > 0
    }

    /// Updates content height with a deadband so sub-pixel rounding cannot cause a resize loop.
    @discardableResult
    mutating func applyContentHeight(_ proposed: Double, deadband: Double = 1.0) -> Bool {
        guard proposed.isFinite else { return false }
        let clamped = max(0, proposed)
        let currentDoc = documentHeight
        let nextDoc = max(max(0, Double(viewportSize.height)), ceil(clamped))
        let changed = (contentHeight == 0 && nextDoc != currentDoc)
            || (abs(nextDoc - currentDoc) >= deadband && abs(clamped - contentHeight) >= deadband)
        if changed || contentHeight == 0 {
            contentHeight = clamped
            scrollY = min(max(0, scrollY), maxScrollY)
            return changed
        }
        return false
    }

    @discardableResult
    mutating func applyMetrics(_ metrics: ReaderScrollMetrics, deadband: Double = 1.0) -> Bool {
        readerTop = metrics.readerTop
        showOutline = metrics.showOutline
        drawer = metrics.drawer
        tocFrame = metrics.tocFrame
        if !showOutline || !drawer {
            tocDrawerOpen = false
        }
        headings = metrics.headings
        return applyContentHeight(metrics.contentHeight, deadband: deadband)
    }

    mutating func beginNewDocument() {
        headings = []
        showOutline = false
        drawer = false
        tocFrame = nil
        tocDrawerOpen = false
        modalOpen = false
        scrollableOverlayRects = []
        latestRestoreSeq = 0
        cancelledRestoreSeq = 0
    }

    mutating func resetViewportSyncCache() {
        hasSentViewport = false
    }

    func shouldSendViewport(width: Double, height: Double, top: Double, deadband: Double = 1.0) -> Bool {
        guard width.isFinite, height.isFinite, top.isFinite else { return false }
        if !hasSentViewport { return true }
        return abs(width - lastSentWidth) >= deadband
            || abs(height - lastSentHeight) >= deadband
            || abs(top - lastSentTop) >= deadband
    }

    mutating func recordSentViewport(width: Double, height: Double, top: Double) {
        hasSentViewport = true
        lastSentWidth = width
        lastSentHeight = height
        lastSentTop = top
    }

    /// Drops stale async restore scroll requests after the user has scrolled.
    mutating func shouldAcceptScroll(restoreSeq: Int?) -> Bool {
        guard let seq = restoreSeq else { return true }
        if seq <= cancelledRestoreSeq || seq < latestRestoreSeq { return false }
        if seq > latestRestoreSeq { latestRestoreSeq = seq }
        return true
    }

    @discardableResult
    mutating func cancelActiveRestoration() -> Bool {
        guard latestRestoreSeq > cancelledRestoreSeq else { return false }
        cancelledRestoreSeq = latestRestoreSeq
        return true
    }

    func shallowHeadings() -> [ReaderHeadingMetric] {
        let shallow = headings.filter { $0.level <= 3 }
        return shallow.isEmpty ? headings : shallow
    }

    func hasDeepHeadings() -> Bool {
        shallowHeadings().count < headings.count
    }

    func visibleHeadings(expanded: Bool) -> [ReaderHeadingMetric] {
        expanded ? headings : shallowHeadings()
    }

    func activeHeadingID(expanded: Bool) -> String? {
        let threshold = scrollY + readerTop + 120
        var current: String?
        for item in visibleHeadings(expanded: expanded) {
            if item.top < threshold {
                current = item.id
            } else {
                break
            }
        }
        return current
    }

    struct TocJumpPlan: Equatable, Sendable {
        let preJumpY: Double?
        let targetY: Double
        let animated: Bool
    }

    func targetY(for heading: ReaderHeadingMetric) -> Double {
        min(maxScrollY, max(0, heading.top - (readerTop + 24)))
    }

    func tocJumpPlan(for heading: ReaderHeadingMetric, reduceMotion: Bool) -> TocJumpPlan {
        let target = targetY(for: heading)
        let current = scrollY
        let distance = abs(target - current)
        if reduceMotion || distance < 1 || viewportSize.height <= 0 {
            return TocJumpPlan(preJumpY: nil, targetY: target, animated: false)
        }
        let vh = Double(viewportSize.height)
        if distance > vh * 3 {
            let dir = target > current ? 1.0 : -1.0
            let preJump = ReaderScrollCore.clampedScrollY(target - dir * vh * 0.9, maxScrollY: maxScrollY)
            return TocJumpPlan(preJumpY: preJump, targetY: target, animated: true)
        }
        return TocJumpPlan(preJumpY: nil, targetY: target, animated: true)
    }

    /// Matches reader.js `currentPosition()` so positions round-trip seamlessly across scroll modes.
    func currentPosition() -> ReaderPosition {
        let line = scrollY + readerTop + 62
        var found: ReaderHeadingMetric?
        for item in headings {
            if item.top <= line {
                found = item
            } else {
                break
            }
        }
        let maxY = max(1, documentHeight - max(0, Double(viewportSize.height)))
        return ReaderPosition(
            heading: found.map { String($0.heading.prefix(500)) } ?? "",
            index: found?.index ?? -1,
            offset: found.map { line - $0.top } ?? scrollY,
            fraction: min(1, max(0, scrollY / maxY))
        )
    }

    static func clampedScrollY(_ target: Double, maxScrollY: Double) -> Double {
        guard target.isFinite else { return 0 }
        return min(max(0, maxScrollY), max(0, target))
    }

    static let selectionAutoscrollEdgeInset: Double = 36
    static let selectionAutoscrollMaxSpeed: Double = 2200

    /// Computes vertical scroll delta (pt) for drag-selection autoscroll from the pointer's
    /// Y coordinate relative to the visible viewport `[0, viewportHeight]`.
    static func selectionAutoscrollDelta(
        visibleY: Double,
        viewportHeight: Double,
        deltaTime: Double,
        edgeInset: Double = selectionAutoscrollEdgeInset,
        maxSpeed: Double = selectionAutoscrollMaxSpeed
    ) -> Double {
        guard visibleY.isFinite, viewportHeight.isFinite, viewportHeight > 0,
              deltaTime.isFinite, deltaTime > 0 else { return 0 }
        let inset = min(edgeInset, viewportHeight * 0.25)
        guard inset > 0 else { return 0 }
        let dt = min(deltaTime, 0.05)

        let rawOvershoot: Double
        let direction: Double
        if visibleY > viewportHeight - inset {
            rawOvershoot = visibleY - (viewportHeight - inset)
            direction = 1.0
        } else if visibleY < inset {
            rawOvershoot = inset - visibleY
            direction = -1.0
        } else {
            return 0
        }

        let speed: Double
        if rawOvershoot <= inset {
            let ratio = rawOvershoot / inset
            speed = 60 + 540 * ratio * ratio
        } else {
            let extra = rawOvershoot - inset
            speed = min(maxSpeed, 600 + extra * 16)
        }
        return direction * speed * dt
    }

    static func wheelAxis(deltaX: Double, deltaY: Double, current: ReaderWheelGestureAxis) -> ReaderWheelGestureAxis {
        if current != .undecided { return current }
        let absX = abs(deltaX)
        let absY = abs(deltaY)
        guard absX > 0.1 || absY > 0.1 else { return .undecided }
        return absX > absY ? .horizontal : .vertical
    }

    func routeWheel(locationInWebView: CGPoint, axis: ReaderWheelGestureAxis, inScrollableToc: Bool) -> ReaderWheelTarget {
        if inScrollableToc { return .tocScrollView }
        if modalOpen { return .webView }
        if scrollableOverlayRects.contains(where: { $0.contains(locationInWebView) }) { return .webView }
        if axis == .horizontal { return .webView }
        return .outerScrollView
    }
}
