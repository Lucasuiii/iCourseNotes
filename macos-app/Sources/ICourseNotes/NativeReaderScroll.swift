import AppKit
import WebKit

final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

final class ReaderWKWebView: WKWebView {
    weak var nativeContainer: NativeReaderScrollContainer?

    override func scrollWheel(with event: NSEvent) {
        if let container = nativeContainer, container.handleFallbackScrollWheel(event) {
            return
        }
        super.scrollWheel(with: event)
    }

    override func mouseDown(with event: NSEvent) {
        nativeContainer?.handleWebMouseDown(event)
        super.mouseDown(with: event)
    }
}

// MARK: - Container View

final class NativeReaderScrollContainer: NSView {
    let scrollView = NSScrollView()
    let documentView = FlippedView()
    let webView: ReaderWKWebView
    let progressBar = NativeReaderProgressBar()
    let tocView = NativeReaderTocView(frame: NSRect(x: 0, y: 0, width: 200, height: 300))

    var core = ReaderScrollCore()
    var onSavePosition: ((ReaderPosition) -> Void)?
    var onTocDrawerChange: ((Bool, Bool) -> Void)?
    var onScrollGestureStart: (() -> Void)?
    var onViewportSync: ((Double, Double, Double) -> Void)?
    var onUserInterruptRestoration: (() -> Void)?
    var isActiveProvider: (() -> Bool)?

    private var lastDrawerState: (active: Bool, open: Bool)?
    private var tocExpanded = false
    private var programmaticScrollDepth = 0
    private var inScrollBurst = false
    private var isForwardingWheel = false
    private var wheelAxis: ReaderWheelGestureAxis = .undecided
    private var positionSaveWorkItem: DispatchWorkItem?
    private var viewportSyncWorkItem: DispatchWorkItem?
    private var positionDirty = false
    private var showingSummary = false

    func setSummaryOpen(_ open: Bool) {
        guard open != showingSummary else { return }
        flushPositionIfNeeded()
        showingSummary = open
    }
    private nonisolated(unsafe) var wheelMonitor: Any?
    private nonisolated(unsafe) var dragMonitor: Any?
    private nonisolated(unsafe) var autoscrollTimer: Timer?
    private var lastAutoscrollTimestamp: CFTimeInterval = 0
    private var selectionDragActive = false
    private var selectionDragMoved = false
    private var selectionDragOrigin: NSPoint = .zero
    private var selectionDragEventNumber = 0
    private var selectionDragClickCount = 1
    private var selectionDragModifiers: NSEvent.ModifierFlags = []

    init(configuration: WKWebViewConfiguration) {
        self.webView = ReaderWKWebView(frame: .zero, configuration: configuration)
        super.init(frame: .zero)
        wantsLayer = true
        setup()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    deinit {
        if let wheelMonitor {
            NSEvent.removeMonitor(wheelMonitor)
        }
        if let dragMonitor {
            NSEvent.removeMonitor(dragMonitor)
        }
        autoscrollTimer?.invalidate()
        NotificationCenter.default.removeObserver(self)
    }

    private func setup() {
        scrollView.drawsBackground = false
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = false
        scrollView.autohidesScrollers = true
        scrollView.scrollerStyle = .overlay
        scrollView.automaticallyAdjustsContentInsets = false
        scrollView.borderType = .noBorder
        scrollView.translatesAutoresizingMaskIntoConstraints = false
        scrollView.contentView.drawsBackground = false
        scrollView.contentView.postsBoundsChangedNotifications = true
        scrollView.contentView.postsFrameChangedNotifications = true

        documentView.frame = CGRect(x: 0, y: 0, width: 800, height: 600)
        webView.frame = documentView.bounds
        webView.nativeContainer = self
        documentView.addSubview(webView)
        scrollView.documentView = documentView

        tocView.isHidden = true
        tocView.onDepthChange = { [weak self] expanded in
            guard let self else { return }
            self.tocExpanded = expanded
            self.tocView.setActiveID(self.core.activeHeadingID(expanded: expanded))
            self.layoutOverlays()
        }
        tocView.onSelectHeading = { [weak self] heading in
            guard let self else { return }
            if self.core.cancelActiveRestoration() {
                self.onUserInterruptRestoration?()
            }
            if self.core.tocDrawerOpen {
                self.core.tocDrawerOpen = false
                self.layoutOverlays()
                self.emitDrawerState()
            }
            let reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
            let plan = self.core.tocJumpPlan(for: heading, reduceMotion: reduceMotion)
            if let preJumpY = plan.preJumpY {
                self.scrollTo(y: preJumpY, animated: false, restoreSeq: nil)
            }
            self.scrollTo(y: plan.targetY, animated: plan.animated, restoreSeq: nil, duration: 0.22, timing: .easeOut)
            if plan.targetY > 12 && self.core.maxScrollY > 0 {
                self.progressBar.update(
                    fraction: min(1, max(0, plan.targetY / self.core.maxScrollY)),
                    show: true,
                    fromUserScroll: true
                )
            }
            if !reduceMotion {
                let headingID = heading.id
                let delay: TimeInterval = plan.animated ? 0.2 : 0.0
                DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
                    guard let self,
                          let data = try? JSONSerialization.data(withJSONObject: [headingID]),
                          let json = String(data: data, encoding: .utf8) else { return }
                    self.webView.evaluateJavaScript("window.ICSApp && window.ICSApp.flashHeading && window.ICSApp.flashHeading((\(json))[0])")
                }
            }
            self.markPositionDirtyAndScheduleSave()
        }

        addSubview(scrollView)
        addSubview(progressBar)
        addSubview(tocView)

        NSLayoutConstraint.activate([
            scrollView.topAnchor.constraint(equalTo: topAnchor),
            scrollView.leadingAnchor.constraint(equalTo: leadingAnchor),
            scrollView.trailingAnchor.constraint(equalTo: trailingAnchor),
            scrollView.bottomAnchor.constraint(equalTo: bottomAnchor)
        ])

        let nc = NotificationCenter.default
        nc.addObserver(self, selector: #selector(clipViewBoundsDidChange),
                       name: NSView.boundsDidChangeNotification, object: scrollView.contentView)
        nc.addObserver(self, selector: #selector(clipViewFrameDidChange),
                       name: NSView.frameDidChangeNotification, object: scrollView.contentView)
        nc.addObserver(self, selector: #selector(scrollWillStartLive),
                       name: NSScrollView.willStartLiveScrollNotification, object: scrollView)
        nc.addObserver(self, selector: #selector(scrollDidEndLive),
                       name: NSScrollView.didEndLiveScrollNotification, object: scrollView)

        installWheelMonitor()
        installDragMonitor()
    }

    func teardown() {
        endSelectionDrag()
        flushPositionIfNeeded()
        positionSaveWorkItem?.cancel()
        positionSaveWorkItem = nil
        viewportSyncWorkItem?.cancel()
        viewportSyncWorkItem = nil
        progressBar.cancelTimers()
        if let wheelMonitor {
            NSEvent.removeMonitor(wheelMonitor)
            self.wheelMonitor = nil
        }
        if let dragMonitor {
            NSEvent.removeMonitor(dragMonitor)
            self.dragMonitor = nil
        }
        NotificationCenter.default.removeObserver(self)
        webView.nativeContainer = nil
    }

    func setAccent(_ accent: String) {
        progressBar.accentName = accent
        tocView.accentName = accent
    }

    func beginNewDocument() {
        endSelectionDrag()
        flushPositionIfNeeded()
        showingSummary = false
        core.beginNewDocument()
        tocView.isHidden = true
        layoutOverlays()
        emitDrawerState()
    }

    func applyMetrics(_ metrics: ReaderScrollMetrics) {
        core.viewportSize = scrollView.contentView.bounds.size
        let heightChanged = core.applyMetrics(metrics)
        if heightChanged || abs(Double(documentView.frame.height) - core.documentHeight) >= 1.0 {
            syncDocumentFrame()
        }
        let activeID = core.activeHeadingID(expanded: tocExpanded)
        tocView.updateHeadings(core.headings, activeID: activeID)
        layoutOverlays()
        updateProgress(fromUserScroll: false)
        emitDrawerState()
    }

    func applyOverlayState(modalOpen: Bool, scrollableRects: [CGRect]) {
        core.modalOpen = modalOpen
        core.scrollableOverlayRects = scrollableRects
    }

    func toggleTocDrawer() {
        guard core.showOutline, core.drawer else { return }
        core.tocDrawerOpen.toggle()
        layoutOverlays()
        emitDrawerState()
    }

    func closeTocDrawerIfOpen() {
        guard core.tocDrawerOpen else { return }
        core.tocDrawerOpen = false
        layoutOverlays()
        emitDrawerState()
    }

    func scrollTo(y: Double, contentHeight: Double? = nil, animated: Bool, restoreSeq: Int?,
                  duration: TimeInterval = 0.24, timing: CAMediaTimingFunctionName = .easeInEaseOut) {
        core.viewportSize = scrollView.contentView.bounds.size
        if let contentHeight, contentHeight.isFinite, contentHeight >= 0 {
            if core.applyContentHeight(contentHeight) || abs(Double(documentView.frame.height) - core.documentHeight) >= 1.0 {
                syncDocumentFrame()
            }
        }
        guard core.shouldAcceptScroll(restoreSeq: restoreSeq) else { return }
        let clamped = ReaderScrollCore.clampedScrollY(y, maxScrollY: core.maxScrollY)
        let clipView = scrollView.contentView
        if abs(Double(clipView.bounds.origin.y) - clamped) < 0.5 {
            core.scrollY = clamped
            syncViewportIfDirty()
            updateProgress(fromUserScroll: false)
            tocView.setActiveID(core.activeHeadingID(expanded: tocExpanded))
            return
        }
        programmaticScrollDepth += 1
        if animated {
            NSAnimationContext.runAnimationGroup({ ctx in
                ctx.duration = duration
                ctx.timingFunction = CAMediaTimingFunction(name: timing)
                clipView.animator().setBoundsOrigin(NSPoint(x: 0, y: clamped))
            }, completionHandler: { [weak self] in
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.programmaticScrollDepth = max(0, self.programmaticScrollDepth - 1)
                    self.scrollView.reflectScrolledClipView(self.scrollView.contentView)
                    self.core.scrollY = Double(self.scrollView.contentView.bounds.origin.y)
                    self.updateProgress(fromUserScroll: false)
                    self.tocView.setActiveID(self.core.activeHeadingID(expanded: self.tocExpanded))
                    self.syncViewportIfDirty()
                    if self.programmaticScrollDepth == 0 { self.flushPositionIfNeeded() }
                }
            })
        } else {
            clipView.setBoundsOrigin(NSPoint(x: 0, y: clamped))
            scrollView.reflectScrolledClipView(clipView)
            core.scrollY = clamped
            programmaticScrollDepth = max(0, programmaticScrollDepth - 1)
            updateProgress(fromUserScroll: false)
            tocView.setActiveID(core.activeHeadingID(expanded: tocExpanded))
            syncViewportIfDirty()
        }
    }

    func scrollBy(deltaY: Double, animated: Bool) {
        if core.cancelActiveRestoration() {
            onUserInterruptRestoration?()
        }
        let next = ReaderScrollCore.clampedScrollY(core.scrollY + deltaY, maxScrollY: core.maxScrollY)
        scrollTo(y: next, animated: animated, restoreSeq: nil)
        markPositionDirtyAndScheduleSave()
    }

    func handleKeyScroll(keyCode: UInt16, shift: Bool) -> Bool {
        let vh = Double(scrollView.contentView.bounds.height)
        guard vh > 0 else { return false }
        switch keyCode {
        case 53: // Escape
            if core.tocDrawerOpen {
                closeTocDrawerIfOpen()
                return true
            }
            return false
        case 125: // ArrowDown
            scrollBy(deltaY: vh * 0.5, animated: true)
            return true
        case 126: // ArrowUp
            scrollBy(deltaY: -vh * 0.5, animated: true)
            return true
        case 121: // PageDown
            scrollBy(deltaY: vh * 0.85, animated: true)
            return true
        case 116: // PageUp
            scrollBy(deltaY: -vh * 0.85, animated: true)
            return true
        case 115: // Home
            if core.cancelActiveRestoration() { onUserInterruptRestoration?() }
            scrollTo(y: 0, animated: true, restoreSeq: nil)
            markPositionDirtyAndScheduleSave()
            return true
        case 119: // End
            if core.cancelActiveRestoration() { onUserInterruptRestoration?() }
            scrollTo(y: core.maxScrollY, animated: true, restoreSeq: nil)
            markPositionDirtyAndScheduleSave()
            return true
        case 49: // Space
            scrollBy(deltaY: (shift ? -1 : 1) * vh * 0.85, animated: true)
            return true
        default:
            return false
        }
    }

    func syncViewportIfDirty() {
        let size = scrollView.contentView.bounds.size
        let w = Double(size.width)
        let h = Double(size.height)
        let top = max(0, Double(scrollView.contentView.bounds.origin.y))
        guard w > 0, h > 0, core.shouldSendViewport(width: w, height: h, top: top) else { return }
        core.recordSentViewport(width: w, height: h, top: top)
        onViewportSync?(w, h, top)
    }

    func flushPositionIfNeeded() {
        positionSaveWorkItem?.cancel()
        positionSaveWorkItem = nil
        guard positionDirty else { return }
        positionDirty = false
        if !showingSummary { onSavePosition?(core.currentPosition()) }
    }

    func handleWebMouseDown(_ event: NSEvent) {
        closeTocDrawerIfOpen()
        syncViewportIfDirty()
        endSelectionDrag()
        guard event.type == .leftMouseDown,
              !core.modalOpen,
              isActiveProvider?() ?? true else { return }
        let docPoint = documentView.convert(event.locationInWindow, from: nil)
        guard !core.scrollableOverlayRects.contains(where: { $0.contains(docPoint) }) else { return }
        selectionDragActive = true
        selectionDragMoved = false
        selectionDragOrigin = event.locationInWindow
        selectionDragEventNumber = event.eventNumber
        selectionDragClickCount = max(1, event.clickCount)
        selectionDragModifiers = event.modifierFlags
    }

    func handleFallbackScrollWheel(_ event: NSEvent) -> Bool {
        routeAndForwardWheel(event)
    }

    override func layout() {
        super.layout()
        core.viewportSize = scrollView.contentView.bounds.size
        syncDocumentFrame()
        layoutOverlays()
    }

    // MARK: - Wheel Forwarding

    private func installWheelMonitor() {
        wheelMonitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self] event in
            guard let self else { return event }
            return self.routeAndForwardWheel(event) ? nil : event
        }
    }

    // MARK: - Drag Selection Autoscroll

    private func installDragMonitor() {
        dragMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDragged, .leftMouseUp]) { [weak self] event in
            guard let self else { return event }
            if event.type == .leftMouseUp {
                self.endSelectionDrag()
                return event
            }
            guard self.selectionDragActive,
                  let window = self.window,
                  event.window === window else { return event }
            if self.core.modalOpen || !(self.isActiveProvider?() ?? true) {
                self.endSelectionDrag()
                return event
            }
            self.selectionDragModifiers = event.modifierFlags
            if !self.selectionDragMoved {
                let dx = event.locationInWindow.x - self.selectionDragOrigin.x
                let dy = event.locationInWindow.y - self.selectionDragOrigin.y
                if hypot(dx, dy) >= 2.0 {
                    self.selectionDragMoved = true
                }
            }
            if self.selectionDragMoved {
                self.updateSelectionAutoscrollTimer(for: event.locationInWindow)
            }
            return event
        }
    }

    private func updateSelectionAutoscrollTimer(for locationInWindow: NSPoint) {
        let clipView = scrollView.contentView
        let inClip = clipView.convert(locationInWindow, from: nil)
        let visibleY = Double(inClip.y - clipView.bounds.origin.y)
        let vh = Double(clipView.bounds.height)
        let delta = ReaderScrollCore.selectionAutoscrollDelta(
            visibleY: visibleY,
            viewportHeight: vh,
            deltaTime: 1.0 / 60.0
        )
        if delta != 0 {
            if autoscrollTimer == nil {
                lastAutoscrollTimestamp = CACurrentMediaTime()
                let timer = Timer(timeInterval: 1.0 / 60.0, repeats: true) { [weak self] _ in
                    self?.tickSelectionAutoscroll()
                }
                RunLoop.main.add(timer, forMode: .common)
                autoscrollTimer = timer
            }
        } else {
            stopSelectionAutoscrollTimer()
        }
    }

    private func tickSelectionAutoscroll() {
        guard selectionDragActive,
              selectionDragMoved,
              NSEvent.pressedMouseButtons & 1 != 0,
              let window = self.window,
              window.isVisible,
              window.isKeyWindow,
              window.attachedSheet == nil,
              NSApp.modalWindow == nil,
              !core.modalOpen,
              isActiveProvider?() ?? true else {
            endSelectionDrag()
            return
        }

        let now = CACurrentMediaTime()
        let dt = now - lastAutoscrollTimestamp
        lastAutoscrollTimestamp = now
        let locationInWindow = window.mouseLocationOutsideOfEventStream
        let clipView = scrollView.contentView
        let inClip = clipView.convert(locationInWindow, from: nil)
        let visibleY = Double(inClip.y - clipView.bounds.origin.y)
        let vh = Double(clipView.bounds.height)
        let delta = ReaderScrollCore.selectionAutoscrollDelta(
            visibleY: visibleY,
            viewportHeight: vh,
            deltaTime: dt
        )
        guard delta != 0 else {
            stopSelectionAutoscrollTimer()
            return
        }

        let nextY = ReaderScrollCore.clampedScrollY(core.scrollY + delta, maxScrollY: core.maxScrollY)
        guard abs(nextY - core.scrollY) >= 0.5 else { return }

        if core.cancelActiveRestoration() {
            onUserInterruptRestoration?()
        }
        clipView.setBoundsOrigin(NSPoint(x: 0, y: nextY))
        scrollView.reflectScrolledClipView(clipView)

        if let synthetic = NSEvent.mouseEvent(
            with: .leftMouseDragged,
            location: locationInWindow,
            modifierFlags: selectionDragModifiers,
            timestamp: ProcessInfo.processInfo.systemUptime,
            windowNumber: window.windowNumber,
            context: nil,
            eventNumber: selectionDragEventNumber,
            clickCount: selectionDragClickCount,
            pressure: 1.0
        ) {
            webView.mouseDragged(with: synthetic)
        }
    }

    private func stopSelectionAutoscrollTimer() {
        autoscrollTimer?.invalidate()
        autoscrollTimer = nil
    }

    private func endSelectionDrag() {
        stopSelectionAutoscrollTimer()
        selectionDragActive = false
        selectionDragMoved = false
    }

    private func routeAndForwardWheel(_ event: NSEvent) -> Bool {
        guard !isForwardingWheel,
              let window = self.window,
              event.window === window,
              window.isVisible,
              window.attachedSheet == nil,
              NSApp.modalWindow == nil,
              isActiveProvider?() ?? true else { return false }

        if event.phase == .mayBegin || event.phase == .began || (event.phase.isEmpty && event.momentumPhase.isEmpty) {
            wheelAxis = .undecided
        }
        let localInContainer = convert(event.locationInWindow, from: nil)
        guard bounds.contains(localInContainer) else { return false }
        if let contentView = window.contentView,
           let hit = contentView.hitTest(event.locationInWindow),
           hit !== self, !hit.isDescendant(of: self) {
            return false
        }

        let inScrollableToc = tocView.hasScrollableOverflow && tocView.scrollViewContains(pointInWindow: event.locationInWindow)
        wheelAxis = ReaderScrollCore.wheelAxis(
            deltaX: Double(event.scrollingDeltaX),
            deltaY: Double(event.scrollingDeltaY),
            current: wheelAxis
        )
        let docPoint = documentView.convert(event.locationInWindow, from: nil)
        let target = core.routeWheel(
            locationInWebView: docPoint,
            axis: wheelAxis,
            inScrollableToc: inScrollableToc
        )

        if event.phase == .ended || event.phase == .cancelled || event.momentumPhase == .ended {
            wheelAxis = .undecided
        }

        guard target == .outerScrollView else { return false }

        isForwardingWheel = true
        defer { isForwardingWheel = false }
        scrollView.scrollWheel(with: event)
        return true
    }

    // MARK: - Scroll & Resize Handling

    @objc private func scrollWillStartLive() {
        beginScrollBurstIfNeeded()
    }

    @objc private func scrollDidEndLive() {
        inScrollBurst = false
        scheduleIdleCommit(delay: 0.08)
    }

    @objc private func clipViewBoundsDidChange() {
        let newY = max(0, Double(scrollView.contentView.bounds.origin.y))
        core.scrollY = newY
        let isUser = programmaticScrollDepth == 0
        if isUser {
            if core.cancelActiveRestoration() {
                onUserInterruptRestoration?()
            }
            beginScrollBurstIfNeeded()
            positionDirty = true
        }
        updateProgress(fromUserScroll: isUser)
        tocView.setActiveID(core.activeHeadingID(expanded: tocExpanded))
        if isUser {
            scheduleIdleCommit(delay: 0.18)
        }
    }

    @objc private func clipViewFrameDidChange() {
        let size = scrollView.contentView.bounds.size
        guard size.width > 0, size.height > 0 else { return }
        core.viewportSize = size
        syncDocumentFrame()
        layoutOverlays()
        updateProgress(fromUserScroll: false)
        scheduleViewportSync()
    }

    private func beginScrollBurstIfNeeded() {
        guard !inScrollBurst else { return }
        inScrollBurst = true
        onScrollGestureStart?()
    }

    private func markPositionDirtyAndScheduleSave() {
        positionDirty = true
        scheduleIdleCommit(delay: 0.18)
    }

    private func scheduleIdleCommit(delay: Double) {
        positionSaveWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self else { return }
            if self.programmaticScrollDepth > 0 { return }
            self.inScrollBurst = false
            self.syncViewportIfDirty()
            self.flushPositionIfNeeded()
        }
        positionSaveWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: work)
    }

    private func scheduleViewportSync() {
        viewportSyncWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.syncViewportIfDirty()
        }
        viewportSyncWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.04, execute: work)
    }

    private func syncDocumentFrame() {
        // Resizing a document may move the clip view without user input.
        programmaticScrollDepth += 1
        defer { programmaticScrollDepth -= 1 }
        let width = max(0, scrollView.contentView.bounds.width)
        let height = CGFloat(core.documentHeight)
        let targetSize = CGSize(width: width, height: height)
        var sizeChanged = false
        if abs(documentView.frame.width - targetSize.width) >= 0.5 || abs(documentView.frame.height - targetSize.height) >= 0.5 {
            documentView.setFrameSize(targetSize)
            sizeChanged = true
        }
        let webFrame = CGRect(origin: .zero, size: targetSize)
        if abs(webView.frame.width - webFrame.width) >= 0.5 || abs(webView.frame.height - webFrame.height) >= 0.5 {
            webView.frame = webFrame
        }
        let clamped = ReaderScrollCore.clampedScrollY(Double(scrollView.contentView.bounds.origin.y), maxScrollY: core.maxScrollY)
        if abs(Double(scrollView.contentView.bounds.origin.y) - clamped) >= 0.5 {
            scrollView.contentView.setBoundsOrigin(NSPoint(x: 0, y: clamped))
            scrollView.reflectScrolledClipView(scrollView.contentView)
            core.scrollY = clamped
        } else if sizeChanged {
            scrollView.reflectScrolledClipView(scrollView.contentView)
        }
        if sizeChanged { scheduleViewportSync() }
    }

    private func updateProgress(fromUserScroll: Bool) {
        progressBar.update(fraction: core.progressFraction, show: core.showProgressBar, fromUserScroll: fromUserScroll)
    }

    private func layoutOverlays() {
        let top = CGFloat(core.readerTop)
        let w = bounds.width
        let h = bounds.height
        progressBar.frame = CGRect(x: 0, y: max(0, h - top - 2), width: w, height: 2)

        guard core.showOutline, !core.headings.isEmpty else {
            tocView.isHidden = true
            return
        }

        if core.drawer {
            guard core.tocDrawerOpen else {
                tocView.isHidden = true
                return
            }
            let drawerWidth = min(280, max(160, w - 28))
            let drawerMaxHeight = max(120, h - top - 36)
            let drawerHeight = min(drawerMaxHeight, max(120, tocView.preferredHeight))
            tocView.setDrawerStyle(true)
            tocView.frame = CGRect(x: max(14, w - drawerWidth - 14),
                                   y: max(16, h - top - 10 - drawerHeight),
                                   width: drawerWidth,
                                   height: drawerHeight)
            tocView.isHidden = false
        } else if let tocFrame = core.tocFrame {
            let tocTopOffset: CGFloat = 64
            let tocHeight = max(80, h - tocTopOffset - 32)
            let tocY = max(16, h - tocTopOffset - tocHeight)
            tocView.setDrawerStyle(false)
            tocView.frame = CGRect(x: CGFloat(tocFrame.x), y: tocY, width: CGFloat(tocFrame.width), height: tocHeight)
            tocView.isHidden = false
        } else {
            tocView.isHidden = true
        }
    }

    private func emitDrawerState() {
        let active = core.showOutline && core.drawer
        let open = active && core.tocDrawerOpen
        if let last = lastDrawerState, last.active == active && last.open == open { return }
        lastDrawerState = (active, open)
        onTocDrawerChange?(active, open)
    }
}
