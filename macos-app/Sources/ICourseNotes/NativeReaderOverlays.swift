import AppKit
import QuartzCore

// MARK: - AppKit Accent & Surface Palette (matches frontend/reader/reader.css)

enum ReaderPalette {
    private static func dynamic(light: NSColor, dark: NSColor) -> NSColor {
        NSColor(name: nil) { appearance in
            appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light
        }
    }

    private static func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> NSColor {
        NSColor(srgbRed: r / 255, green: g / 255, blue: b / 255, alpha: a)
    }

    static func accent(name: String) -> NSColor {
        let accent = AppAccent(rawValue: name) ?? .clay
        let light = accent.lightRGB, dark = accent.darkRGB
        return dynamic(light: NSColor(srgbRed: light.0, green: light.1, blue: light.2, alpha: 1),
                       dark: NSColor(srgbRed: dark.0, green: dark.1, blue: dark.2, alpha: 1))
    }

    static func progressColors(name: String, appearance: NSAppearance) -> (CGColor, CGColor) {
        let base = accent(name: name).resolvedColor(for: appearance)
        let dark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        let graphite = name == "graphite"
        let start: CGFloat = graphite ? (dark ? 0.24 : 0.22) : (dark || name == "clay" ? 0.28 : 0.26)
        let end: CGFloat = graphite ? (dark ? 0.68 : 0.62) : (dark ? 0.78 : 0.72)
        return (base.withAlphaComponent(start).cgColor, base.withAlphaComponent(end).cgColor)
    }

    static let paper = dynamic(light: rgb(251, 249, 244), dark: rgb(27, 26, 24))
    static let card = dynamic(light: rgb(243, 239, 229), dark: rgb(38, 36, 31))
    static let text = dynamic(light: rgb(44, 42, 38), dark: rgb(230, 225, 214))
    static let faint = dynamic(light: rgb(156, 150, 139), dark: rgb(125, 119, 108))
    static let rule = dynamic(light: rgb(60, 50, 30, 0.10), dark: rgb(255, 245, 225, 0.09))
}

final class NativeReaderProgressBar: NSView {
    private let gradientLayer = CAGradientLayer()
    private var fraction: Double = 0
    private var visible = false
    private var active = false
    private var fadeWorkItem: DispatchWorkItem?
    var accentName = "clay" {
        didSet {
            if accentName != oldValue { updateColors() }
        }
    }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.masksToBounds = true
        gradientLayer.startPoint = CGPoint(x: 0, y: 0.5)
        gradientLayer.endPoint = CGPoint(x: 1, y: 0.5)
        gradientLayer.anchorPoint = CGPoint(x: 0, y: 0.5)
        gradientLayer.opacity = 0
        layer?.addSublayer(gradientLayer)
        updateColors()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func layout() {
        super.layout()
        updateGeometry()
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        updateColors()
    }

    func update(fraction: Double, show: Bool, fromUserScroll: Bool) {
        self.fraction = min(1, max(0, fraction))
        self.visible = show
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        updateGeometry()
        CATransaction.commit()

        if !show {
            fadeWorkItem?.cancel()
            fadeWorkItem = nil
            setOpacity(0, duration: 0.25)
            active = false
            return
        }

        if fromUserScroll {
            if !active {
                active = true
                setOpacity(0.85, duration: 0.15)
            }
            fadeWorkItem?.cancel()
            let item = DispatchWorkItem { [weak self] in
                guard let self, self.visible else { return }
                self.active = false
                self.setOpacity(0.16, duration: 0.35)
            }
            fadeWorkItem = item
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.2, execute: item)
        } else if !active {
            setOpacity(0.16, duration: 0.25)
        }
    }

    func cancelTimers() {
        fadeWorkItem?.cancel()
        fadeWorkItem = nil
    }

    private func setOpacity(_ value: Float, duration: CFTimeInterval) {
        CATransaction.begin()
        CATransaction.setAnimationDuration(duration)
        gradientLayer.opacity = value
        CATransaction.commit()
    }

    private func updateGeometry() {
        gradientLayer.bounds = CGRect(x: 0, y: 0, width: bounds.width, height: bounds.height)
        gradientLayer.position = CGPoint(x: 0, y: bounds.height / 2)
        gradientLayer.transform = CATransform3DMakeScale(CGFloat(max(0, fraction)), 1, 1)
    }

    private func updateColors() {
        let (start, end) = ReaderPalette.progressColors(name: accentName, appearance: effectiveAppearance)
        gradientLayer.colors = [start, end]
    }
}

private final class TocRowView: NSView {
    let heading: ReaderHeadingMetric
    private let indicator = CALayer()
    private let titleField = NSTextField(labelWithString: "")
    private let onClick: (ReaderHeadingMetric) -> Void
    private var active = false
    private var hovered = false
    private var accentColor: NSColor
    private var tracking: NSTrackingArea?

    init(heading: ReaderHeadingMetric, accentColor: NSColor, onClick: @escaping (ReaderHeadingMetric) -> Void) {
        self.heading = heading
        self.accentColor = accentColor
        self.onClick = onClick
        super.init(frame: .zero)
        wantsLayer = true
        indicator.frame = CGRect(x: 0, y: 0, width: 1.5, height: 22)
        layer?.addSublayer(indicator)

        titleField.stringValue = heading.label
        titleField.font = .systemFont(ofSize: 12.5)
        titleField.lineBreakMode = .byTruncatingTail
        titleField.cell?.truncatesLastVisibleLine = true
        titleField.translatesAutoresizingMaskIntoConstraints = false
        titleField.toolTip = heading.label
        addSubview(titleField)

        let indent: CGFloat = heading.level >= 5 ? 36 : (heading.level == 4 ? 24 : 12)
        NSLayoutConstraint.activate([
            heightAnchor.constraint(equalToConstant: 23),
            titleField.leadingAnchor.constraint(equalTo: leadingAnchor, constant: indent),
            titleField.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -4),
            titleField.centerYAnchor.constraint(equalTo: centerYAnchor)
        ])
        refreshAppearance()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    override func layout() {
        super.layout()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        indicator.frame = CGRect(x: 0, y: 0, width: 1, height: bounds.height)
        CATransaction.commit()
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let tracking { removeTrackingArea(tracking) }
        let area = NSTrackingArea(
            rect: bounds,
            options: [.mouseEnteredAndExited, .activeInKeyWindow, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(area)
        tracking = area
    }

    override func mouseEntered(with event: NSEvent) {
        hovered = true
        refreshAppearance()
    }

    override func mouseExited(with event: NSEvent) {
        hovered = false
        refreshAppearance()
    }

    override func mouseDown(with event: NSEvent) {
        onClick(heading)
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        refreshAppearance()
    }

    func setState(active: Bool, accentColor: NSColor) {
        self.active = active
        self.accentColor = accentColor
        refreshAppearance()
    }

    private func refreshAppearance() {
        let resolvedText: NSColor = active ? accentColor : (hovered ? ReaderPalette.text : ReaderPalette.faint)
        titleField.textColor = resolvedText
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        indicator.backgroundColor = ReaderPalette.rule.resolvedColor(for: effectiveAppearance).cgColor
        indicator.frame = CGRect(x: 0, y: 0, width: 1, height: bounds.height)
        CATransaction.commit()
    }
}

private extension NSColor {
    func resolvedColor(for appearance: NSAppearance) -> NSColor {
        var resolved = self
        appearance.performAsCurrentDrawingAppearance {
            resolved = self.usingColorSpace(.sRGB) ?? self
        }
        return resolved
    }
}

final class NativeReaderTocView: NSView {
    private let headerView = NSView()
    private let titleLabel = NSTextField(labelWithString: "目录")
    private let depthGroup = NSView()
    private let shallowButton = NSButton(title: "章节", target: nil, action: nil)
    private let allButton = NSButton(title: "全部", target: nil, action: nil)
    private let scrollView = NSScrollView()
    private let listDoc = FlippedView()
    private let stack = NSStackView()
    private let activeIndicator = CALayer()
    private var lastUserScrollAt: CFTimeInterval = 0

    private var rows: [TocRowView] = []
    private var allHeadings: [ReaderHeadingMetric] = []
    private var expandedOutline = false
    private var activeID: String?
    private var drawerStyle = false
    var accentName = "clay" {
        didSet {
            if accentName != oldValue { updateActiveStyle() }
        }
    }
    var onSelectHeading: ((ReaderHeadingMetric) -> Void)?
    var onDepthChange: ((Bool) -> Void)?

    var preferredHeight: CGFloat {
        let rowHeight: CGFloat = 23
        let visibleCount = max(1, rows.count)
        return 12 + 24 + 8 + CGFloat(visibleCount) * rowHeight + 12
    }

    var hasScrollableOverflow: Bool {
        guard !isHidden else { return false }
        return listDoc.frame.height > scrollView.contentView.bounds.height + 1
    }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        setup()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    private func setup() {
        titleLabel.font = .systemFont(ofSize: 11, weight: .semibold)
        titleLabel.textColor = ReaderPalette.faint
        titleLabel.translatesAutoresizingMaskIntoConstraints = false

        depthGroup.wantsLayer = true
        depthGroup.layer?.cornerRadius = 6
        depthGroup.translatesAutoresizingMaskIntoConstraints = false

        for (btn, sel) in [(shallowButton, #selector(chooseShallow)), (allButton, #selector(chooseAll))] {
            btn.isBordered = false
            btn.wantsLayer = true
            btn.layer?.cornerRadius = 4
            btn.font = .systemFont(ofSize: 10.5, weight: .medium)
            btn.target = self
            btn.action = sel
            btn.translatesAutoresizingMaskIntoConstraints = false
            depthGroup.addSubview(btn)
        }

        headerView.translatesAutoresizingMaskIntoConstraints = false
        headerView.addSubview(titleLabel)
        headerView.addSubview(depthGroup)
        addSubview(headerView)

        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 0
        stack.translatesAutoresizingMaskIntoConstraints = false
        listDoc.wantsLayer = true
        listDoc.addSubview(stack)

        activeIndicator.frame = CGRect(x: 0, y: 0, width: 1.5, height: 23)
        activeIndicator.cornerRadius = 0.75
        activeIndicator.opacity = 0
        activeIndicator.zPosition = 2
        listDoc.layer?.addSublayer(activeIndicator)

        scrollView.documentView = listDoc
        scrollView.drawsBackground = false
        scrollView.hasVerticalScroller = false
        scrollView.hasHorizontalScroller = false
        scrollView.automaticallyAdjustsContentInsets = false
        scrollView.translatesAutoresizingMaskIntoConstraints = false
        addSubview(scrollView)

        NotificationCenter.default.addObserver(
            self,
            selector: #selector(tocWillStartLiveScroll),
            name: NSScrollView.willStartLiveScrollNotification,
            object: scrollView
        )

        NSLayoutConstraint.activate([
            headerView.topAnchor.constraint(equalTo: topAnchor, constant: 12),
            headerView.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 10),
            headerView.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -12),
            headerView.heightAnchor.constraint(equalToConstant: 24),

            titleLabel.leadingAnchor.constraint(equalTo: headerView.leadingAnchor),
            titleLabel.centerYAnchor.constraint(equalTo: headerView.centerYAnchor),

            depthGroup.trailingAnchor.constraint(equalTo: headerView.trailingAnchor),
            depthGroup.centerYAnchor.constraint(equalTo: headerView.centerYAnchor),
            depthGroup.heightAnchor.constraint(equalToConstant: 20),

            shallowButton.leadingAnchor.constraint(equalTo: depthGroup.leadingAnchor, constant: 2),
            shallowButton.centerYAnchor.constraint(equalTo: depthGroup.centerYAnchor),
            shallowButton.widthAnchor.constraint(equalToConstant: 36),
            shallowButton.heightAnchor.constraint(equalToConstant: 16),

            allButton.leadingAnchor.constraint(equalTo: shallowButton.trailingAnchor, constant: 2),
            allButton.trailingAnchor.constraint(equalTo: depthGroup.trailingAnchor, constant: -2),
            allButton.centerYAnchor.constraint(equalTo: depthGroup.centerYAnchor),
            allButton.widthAnchor.constraint(equalToConstant: 36),
            allButton.heightAnchor.constraint(equalToConstant: 16),

            scrollView.topAnchor.constraint(equalTo: headerView.bottomAnchor, constant: 8),
            scrollView.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 10),
            scrollView.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -10),
            scrollView.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -12),

            stack.topAnchor.constraint(equalTo: listDoc.topAnchor),
            stack.leadingAnchor.constraint(equalTo: listDoc.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: listDoc.trailingAnchor)
        ])

        updateChromeAppearance()
    }

    override func layout() {
        super.layout()
        let contentWidth = max(0, scrollView.contentView.bounds.width)
        stack.layoutSubtreeIfNeeded()
        let fittingHeight = stack.fittingSize.height
        listDoc.frame = CGRect(x: 0, y: 0, width: contentWidth, height: max(fittingHeight, scrollView.contentView.bounds.height))
        updateActiveIndicator(animated: false)
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        updateChromeAppearance()
        updateActiveStyle()
    }

    func setDrawerStyle(_ drawer: Bool) {
        drawerStyle = drawer
        updateChromeAppearance()
    }

    func updateHeadings(_ headings: [ReaderHeadingMetric], activeID: String?) {
        let changed = headings != allHeadings
        allHeadings = headings
        if changed {
            rebuildRows()
        }
        setActiveID(activeID)
    }

    func setActiveID(_ id: String?) {
        guard id != activeID else { return }
        activeID = id
        let animated = !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        updateActiveStyle(animated: animated)
        ensureActiveRowVisible(animated: animated)
    }

    @objc private func tocWillStartLiveScroll() {
        lastUserScrollAt = CACurrentMediaTime()
    }

    deinit {
        NotificationCenter.default.removeObserver(self)
    }

    func scrollViewContains(pointInWindow: NSPoint) -> Bool {
        guard !isHidden else { return false }
        let pt = scrollView.convert(pointInWindow, from: nil)
        return scrollView.bounds.contains(pt)
    }

    @objc private func chooseShallow() {
        guard expandedOutline else { return }
        expandedOutline = false
        rebuildRows()
        updateChromeAppearance()
        onDepthChange?(false)
        updateActiveStyle()
    }

    @objc private func chooseAll() {
        guard !expandedOutline else { return }
        expandedOutline = true
        rebuildRows()
        updateChromeAppearance()
        onDepthChange?(true)
        updateActiveStyle()
    }

    private func rebuildRows() {
        for view in rows {
            stack.removeArrangedSubview(view)
            view.removeFromSuperview()
        }
        rows.removeAll()

        let shallow = allHeadings.filter { $0.level <= 3 }
        let baseShallow = shallow.isEmpty ? allHeadings : shallow
        let hasDeep = baseShallow.count < allHeadings.count
        depthGroup.isHidden = !hasDeep
        let visible = expandedOutline ? allHeadings : baseShallow
        let accent = ReaderPalette.accent(name: accentName)

        for item in visible {
            let row = TocRowView(heading: item, accentColor: accent) { [weak self] heading in
                self?.onSelectHeading?(heading)
            }
            rows.append(row)
            stack.addArrangedSubview(row)
            row.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }
        needsLayout = true
        updateActiveStyle()
    }

    private func updateActiveStyle(animated: Bool = false) {
        let accent = ReaderPalette.accent(name: accentName)
        for row in rows {
            row.setState(active: row.heading.id == activeID, accentColor: accent)
        }
        updateActiveIndicator(animated: animated)
    }

    private func rowRectInListDoc(for index: Int) -> CGRect {
        let row = rows[index]
        guard row.bounds.height > 0 else {
            return CGRect(x: 0, y: CGFloat(index) * 23, width: max(1.5, listDoc.bounds.width), height: 23)
        }
        return listDoc.convert(row.bounds, from: row)
    }

    private func updateActiveIndicator(animated: Bool) {
        let accentCG = ReaderPalette.accent(name: accentName).resolvedColor(for: effectiveAppearance).cgColor
        guard let activeID, let idx = rows.firstIndex(where: { $0.heading.id == activeID }) else {
            CATransaction.begin()
            CATransaction.setDisableActions(!animated)
            activeIndicator.opacity = 0
            CATransaction.commit()
            return
        }
        stack.layoutSubtreeIfNeeded()
        let rowRect = rowRectInListDoc(for: idx)
        let frame = CGRect(x: 0, y: rowRect.origin.y, width: 1.5, height: rowRect.height)
        CATransaction.begin()
        if animated && activeIndicator.opacity > 0.01 {
            CATransaction.setAnimationDuration(0.18)
            CATransaction.setAnimationTimingFunction(CAMediaTimingFunction(name: .easeOut))
        } else {
            CATransaction.setDisableActions(true)
        }
        activeIndicator.backgroundColor = accentCG
        activeIndicator.frame = frame
        activeIndicator.opacity = 1
        CATransaction.commit()
    }

    private func ensureActiveRowVisible(animated: Bool) {
        guard hasScrollableOverflow else { return }
        guard CACurrentMediaTime() - lastUserScrollAt > 0.9 else { return }
        guard let activeID, let idx = rows.firstIndex(where: { $0.heading.id == activeID }) else { return }
        stack.layoutSubtreeIfNeeded()
        let rowRect = rowRectInListDoc(for: idx)
        let rowTop = rowRect.origin.y
        let rowHeight = rowRect.height
        let rowBottom = rowTop + rowHeight
        let pad: CGFloat = 24
        let clipView = scrollView.contentView
        let viewTop = clipView.bounds.origin.y
        let viewHeight = clipView.bounds.height
        let viewBottom = viewTop + viewHeight
        let maxY = max(0, listDoc.frame.height - viewHeight)

        let nextY: CGFloat?
        if rowTop - pad < viewTop {
            nextY = max(0, rowTop - pad)
        } else if rowBottom + pad > viewBottom {
            nextY = min(maxY, rowBottom + pad - viewHeight)
        } else {
            nextY = nil
        }
        guard let targetY = nextY, abs(targetY - viewTop) > 1 else { return }
        if animated {
            NSAnimationContext.runAnimationGroup { ctx in
                ctx.duration = 0.18
                ctx.timingFunction = CAMediaTimingFunction(name: .easeOut)
                clipView.animator().setBoundsOrigin(NSPoint(x: 0, y: targetY))
            }
        } else {
            clipView.setBoundsOrigin(NSPoint(x: 0, y: targetY))
            scrollView.reflectScrolledClipView(clipView)
        }
    }

    private func updateChromeAppearance() {
        let app = effectiveAppearance
        if drawerStyle {
            layer?.backgroundColor = ReaderPalette.card.resolvedColor(for: app).cgColor
            layer?.borderColor = ReaderPalette.rule.resolvedColor(for: app).cgColor
            layer?.borderWidth = 1
            layer?.cornerRadius = 12
            shadow = {
                let s = NSShadow()
                s.shadowBlurRadius = 18
                s.shadowOffset = NSSize(width: 0, height: -6)
                s.shadowColor = NSColor.black.withAlphaComponent(0.14)
                return s
            }()
        } else {
            layer?.backgroundColor = NSColor.clear.cgColor
            layer?.borderWidth = 0
            layer?.cornerRadius = 0
            shadow = nil
        }

        let ruleColor = ReaderPalette.rule.resolvedColor(for: app).cgColor
        let bgColor = ReaderPalette.paper.resolvedColor(for: app).cgColor
        let textColor = ReaderPalette.text.resolvedColor(for: app)
        let faintColor = ReaderPalette.faint.resolvedColor(for: app)

        depthGroup.layer?.backgroundColor = ruleColor
        shallowButton.layer?.backgroundColor = expandedOutline ? NSColor.clear.cgColor : bgColor
        shallowButton.contentTintColor = expandedOutline ? faintColor : textColor
        allButton.layer?.backgroundColor = expandedOutline ? bgColor : NSColor.clear.cgColor
        allButton.contentTintColor = expandedOutline ? textColor : faintColor
    }
}
