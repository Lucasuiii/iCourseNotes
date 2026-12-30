import SwiftUI

enum AppAppearance: String, CaseIterable, Identifiable {
    case system, light, dark

    var id: Self { self }

    var title: String {
        switch self {
        case .system: "跟随系统"
        case .light: "浅色"
        case .dark: "深色"
        }
    }

    var icon: String {
        switch self {
        case .system: "circle.lefthalf.filled"
        case .light: "sun.max"
        case .dark: "moon"
        }
    }

    var nativeAppearance: NSAppearance? {
        switch self {
        case .system: nil
        case .light: NSAppearance(named: .aqua)
        case .dark: NSAppearance(named: .darkAqua)
        }
    }
}

@main
struct ICourseLocalApp: App {
    @State private var model = AppModel()
    @State private var updates = AppUpdates()
    @AppStorage("appAppearance") private var appearance = AppAppearance.system
    @NSApplicationDelegateAdaptor private var delegate: AppDelegate

    var body: some Scene {
        Window("iCourseNotes", id: "main") {
            RootView(appearance: $appearance) { personal in
                model.stopWorkspace()
                LocalAccount.current.defaults.set(personal, forKey: PersonalWorkspace.preference)
                model = AppModel()
            }
                .defaultAppStorage(model.account.defaults)
                .environment(model)
                .tint(AppTheme.accent(for: model.accent))
                .frame(minWidth: 1040, minHeight: 680)
                .onAppear { model.startup() }
                .task { await updates.check(automatic: true) }
                .environment(updates)
                .id(ObjectIdentifier(model))
                .onChange(of: appearance, initial: true) { _, newAppearance in
                    // Native views and the reader inherit the same AppKit appearance.
                    NSApp.appearance = newAppearance.nativeAppearance
                }
        }
        .windowToolbarStyle(.unifiedCompact(showsTitle: false))
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(replacing: .appSettings) {
                Button("设置…") { model.showWorkbench(.settings) }
                    .keyboardShortcut(",")
                    .disabled(model.bridge == nil || model.showSetup)
            }
            NoteSearchCommands()
            CommandMenu("工作台") {
                Button("笔记") { model.showReader() }.keyboardShortcut("1")
                Button("工作台") { model.showWorkbench() }.keyboardShortcut("2")
                    .disabled(model.bridge == nil)
                Divider()
                Button("检查新回放") { model.showWorkbench(.recognize); Task { await model.scan() } }.keyboardShortcut("r", modifiers: [.command, .shift])
                if !model.personal {
                    Button("同步笔记与批注") { Task { await model.syncNotes(includeAnnotations: true) } }.keyboardShortcut("s", modifiers: [.command, .shift])
                }
                Divider()
                Button("当前笔记导出…") { model.showCurrentExport = true }
                    .disabled(model.section != .notes || model.selectedNote == nil || model.exporting != nil)
                Button("批量导出…") { model.showReader(); model.showBatchExport = true }
                    .keyboardShortcut("e", modifiers: [.command, .shift]).disabled(model.exporting != nil)
            }
        }
    }
}

/// Isolated so @FocusedValue updates only this menu command and never invalidates ICourseLocalApp.body.
private struct NoteSearchCommands: Commands {
    @FocusedValue(\.focusNoteSearch) private var focusTarget

    var body: some Commands {
        CommandGroup(after: .textEditing) {
            Button("搜索笔记…") { focusTarget?.invoke() }
                .keyboardShortcut("f")
                .disabled(focusTarget == nil)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@MainActor @Observable
final class NotesToolbarBridge {
    let readerSession = ReaderScrollSession()
    let questions = SQSession()
    var questionPanelWidth: CGFloat = 390
    var undoSignal = 0
    var canUndoHandout = false
    var canExportCurrent = false
    var canReturnToReading = false
    var showTocButton = false
    var tocOpen = false
    var summaryOpen = false
    var annotationsHidden = false
    @ObservationIgnored var onReturnToReading: (() -> Void)?
    @ObservationIgnored var onToggleToc: (() -> Void)?
    @ObservationIgnored var onToggleSummary: (() -> Void)?
    @ObservationIgnored var onToggleAnnotationsVisible: (() -> Void)?
}

struct RootView: View {
    @Environment(AppModel.self) private var model
    @Binding var appearance: AppAppearance
    let switchWorkspace: (Bool) -> Void
    @State private var retainSettings = false
    @AppStorage("notesSidebarVisible") private var notesSidebarVisible = true
    @AppStorage("readerScale") private var readerScale = 1.0
    @AppStorage("hideHandouts") private var hideHandouts = false
    @State private var notesToolbar = NotesToolbarBridge()

    var body: some View {
        @Bindable var model = model
        let reading = model.bridge != nil && model.section == .notes
        Group {
            if model.bridge == nil {
                ProjectPicker()
            } else {
                ZStack {
                    // Keep NotesScreen + WKWebView mounted across section switches for 0ms instant return.
                    NotesScreen(toolbarBridge: notesToolbar, isActive: model.section == .notes)
                        .opacity(model.section == .notes ? 1 : 0)
                        .allowsHitTesting(model.section == .notes)
                        .accessibilityHidden(model.section != .notes)
                    if model.section == .workbench || retainSettings {
                        WorkbenchScreen(retainSettings: $retainSettings, switchWorkspace: switchWorkspace, readerSession: notesToolbar.readerSession)
                            .opacity(model.section == .workbench ? 1 : 0)
                            .disabled(model.section != .workbench)
                            .allowsHitTesting(model.section == .workbench)
                            .accessibilityHidden(model.section != .workbench)
                    }
                }
            }
        }
        .background {
            if reading { AppTheme.paperBackground.ignoresSafeArea(.container, edges: .top) }
        }
        .background(alignment: .bottomLeading) {
            FullScreenChrome(
                reading: reading,
                showQuestionDivider: reading && notesToolbar.questions.open && model.selectedNote != nil,
                questionPanelWidth: notesToolbar.questionPanelWidth,
                appearance: appearance
            )
            .frame(width: 0, height: 0)
        }
        .overlay(alignment: .trailing) {
            if reading && notesToolbar.questions.open && model.selectedNote != nil {
                Rectangle()
                    .fill(Color(nsColor: .separatorColor))
                    .frame(width: 1)
                    .padding(.trailing, notesToolbar.questionPanelWidth)
                    .ignoresSafeArea(.container, edges: .top)
                    .allowsHitTesting(false)
            }
        }
        .toolbarBackground(reading ? .hidden : .automatic, for: .windowToolbar)
        .sheet(isPresented: $model.showSetup) {
            AccountSettings(model: model, onboarding: true, retainDraft: .constant(false), switchWorkspace: { _ in })
                .tint(AppTheme.accent(for: model.accent))
                .interactiveDismissDisabled()
        }
        .toolbar {
            // Left navigation group + centered principal + flexible spacers + far-right primaryAction group.
            ToolbarItemGroup(placement: .navigation) {
                if model.personal {
                    Label("个人工作区", systemImage: "internaldrive").labelStyle(.titleAndIcon)
                        .foregroundStyle(.secondary)
                } else if model.bridge != nil { AttentionButton() }
                if model.bridge != nil, model.section == .notes {
                    Button {
                        notesSidebarVisible.toggle()
                    } label: {
                        Label(notesSidebarVisible ? "收起课程列表" : "显示课程列表", systemImage: "sidebar.leading")
                    }
                    .help(notesSidebarVisible ? "收起课程列表（⌘⌥S）" : "显示课程列表（⌘⌥S）")
                    .keyboardShortcut("s", modifiers: [.command, .option])
                }
            }
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                ToolbarSpacer(.flexible)
            }
            #endif
            ToolbarItem(placement: .principal) {
                if model.bridge != nil {
                    Picker("页面", selection: $model.section) {
                        Text(notesTitle).tag(AppSection.notes)
                        Text("工作台").tag(AppSection.workbench)
                    }
                    .labelsHidden().pickerStyle(.segmented).frame(width: 178)
                }
            }
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                ToolbarSpacer(.flexible)
            }
            #endif
            ToolbarItemGroup(placement: .primaryAction) {
                if model.installer.running && !model.isRecognizeActive {
                    Button { model.showWorkbench(.recognize) } label: {
                        if model.installer.downloading {
                            HStack {
                                ProgressView(value: model.installer.progress).frame(width: 74)
                                Text(model.installer.progress, format: .percent).monospacedDigit()
                            }
                        } else { Text(model.installer.status) }
                    }.help("查看语音模型准备进度")
                }
                if model.currentQueue?.coordinatorAlive == true && !model.isRecognizeActive {
                    RunningChip()
                }
                if model.bridge != nil, model.isRecognizeActive,
                   let qs = model.status?.queues, qs.count > 1 {
                    Menu {
                        ForEach(qs) { q in
                            Button("\(shortTime(q.startedDate)) · \(q.lectures.map { $0.courseTitle ?? "" }.joined(separator: "、")) · \(Labels.status(q.status))") {
                                model.selectedQueue = q.control; Task { await model.refreshStatus() }
                            }
                        }
                    } label: { Label("历史队列", systemImage: "clock.arrow.circlepath") }
                    .help("查看以前的识别队列")
                }
            }
            ToolbarItemGroup(placement: .primaryAction) {
                if reading {
                    if notesToolbar.summaryOpen {
                        Button("返回正文", systemImage: "doc.text") { notesToolbar.onToggleSummary?() }
                            .help("返回正文")
                    } else if !notesToolbar.questions.open {
                        Button { notesToolbar.questions.open = true } label: {
                            Label("随读提问", systemImage: "questionmark.bubble")
                        }
                        .keyboardShortcut("j", modifiers: [.command, .option])
                        .disabled(model.selectedNote == nil)
                        .help("随读提问（⌘⌥J）")
                    }
                    Menu {
                        Button("当前笔记导出…", systemImage: "square.and.arrow.up") { model.showCurrentExport = true }
                            .disabled(!notesToolbar.canExportCurrent || model.exporting != nil)
                        Button("批量导出…") { model.showBatchExport = true }
                            .disabled(model.exporting != nil)
                        Divider()
                        Button(notesToolbar.summaryOpen ? "返回正文" : "标记汇总", systemImage: notesToolbar.summaryOpen ? "doc.text" : "highlighter") {
                            notesToolbar.onToggleSummary?()
                        }
                        Button(notesToolbar.annotationsHidden ? "显示个人批注（M）" : "暂时隐藏个人批注（M）") {
                            notesToolbar.onToggleAnnotationsVisible?()
                        }
                    } label: { Label("分享", systemImage: "square.and.arrow.up") }
                    .menuIndicator(.hidden).help("分享 · 导出与批注")
                }
                Menu {
                    if reading {
                        if notesToolbar.canReturnToReading {
                            Button("返回阅读位置", systemImage: "arrow.uturn.backward") { notesToolbar.onReturnToReading?() }
                        }
                        if notesToolbar.showTocButton && !notesToolbar.questions.open && !notesToolbar.summaryOpen {
                            Button(notesToolbar.tocOpen ? "收起目录" : "展开目录", systemImage: "list.bullet.indent") {
                                notesToolbar.onToggleToc?()
                            }
                        }
                        Toggle("隐藏讲义补充", isOn: $hideHandouts)
                        if notesToolbar.canUndoHandout {
                            Button("撤销润色…") { notesToolbar.undoSignal += 1 }
                        }
                        Menu("字号", systemImage: "textformat.size") {
                            Picker("字号", selection: $readerScale) {
                                Text("小").tag(0.92)
                                Text("标准").tag(1.0)
                                Text("大").tag(1.1)
                                Text("特大").tag(1.22)
                            }.pickerStyle(.inline)
                        }
                        Divider()
                    }
                    appearanceOptions
                } label: { Label("外观", systemImage: appearance.icon) }
                .menuIndicator(.hidden).help("外观")
                .accessibilityValue("\(appearance.title)，\(model.accent.title)")
            }
            if reading, notesToolbar.questions.open, let row = model.selectedNote {
                #if compiler(>=6.2)
                if #available(macOS 26.0, *) {
                    ToolbarItem(placement: .primaryAction) { questionHeader(row) }
                        .sharedBackgroundVisibility(.hidden)
                } else {
                    ToolbarItem(placement: .primaryAction) { questionHeader(row) }
                }
                #else
                ToolbarItem(placement: .primaryAction) { questionHeader(row) }
                #endif
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if model.bridge != nil {
                model.refreshCloudIfStale()
                model.refreshPollIfStale()
            }
        }
        .overlay(alignment: .bottom) {
            Group {
                if let e = model.exporting {
                    ExportProgress(done: e.done, total: e.total, label: e.label)
                } else if model.keychainAccessDenied {
                    HStack(spacing: 12) {
                        Label("已拒绝访问钥匙串，自动刷新已暂停。", systemImage: "lock.slash")
                            .font(.callout)
                        Button("重试授权") { model.retryPersonalWorkspace() }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                    }
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .background(.regularMaterial, in: Capsule())
                    .shadow(radius: 6, y: 2)
                    .padding(.bottom, 16)
                } else if let t = model.toast {
                    ToastView(toast: t).transition(.move(edge: .bottom).combined(with: .opacity))
                }
            }
            .animation(.spring(duration: 0.35), value: model.toast)
        }
    }

    private func questionHeader(_ row: NoteRow) -> some View {
        let chat = notesToolbar.questions
        let title = chat.current.turns.isEmpty ? "随读提问" : chat.current.title
        return HStack(spacing: 6) {
            HStack(spacing: 6) {
                Image(systemName: "plus.bubble")
                Text(title).lineLimit(1).help(title)
                Spacer(minLength: 0)
                Button { chat.open = false } label: {
                    Image(systemName: "xmark").font(.caption).foregroundStyle(.secondary)
                        .frame(width: 22, height: 24).contentShape(Rectangle())
                }.help("关闭随读提问")
            }
            .padding(.leading, 10).padding(.trailing, 3)
            .frame(maxWidth: 238, minHeight: 28)
            .background(.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 8))
            Button { chat.create(row.id) } label: {
                Image(systemName: "plus").frame(width: 26, height: 28).contentShape(Rectangle())
            }.disabled(chat.busy || !chat.ready).help("为当前笔记新建对话")
            Spacer(minLength: 0)
            Button { chat.showHistory = true } label: {
                Image(systemName: "clock.arrow.circlepath").frame(width: 26, height: 28).contentShape(Rectangle())
            }.disabled(chat.busy || !chat.ready).help("对话历史与收藏")
            Button { chat.open = false } label: {
                Image(systemName: "sidebar.trailing").frame(width: 28, height: 28)
                    .background(.primary.opacity(0.055), in: Circle())
            }.keyboardShortcut("j", modifiers: [.command, .option]).help("收起随读提问（⌘⌥J）")
        }
        .buttonStyle(.plain)
        .padding(.leading, 10)
        .frame(width: max(260, notesToolbar.questionPanelWidth - 4))
    }

    @ViewBuilder private var appearanceOptions: some View {
        @Bindable var model = model
        Picker("外观", selection: $appearance) {
            ForEach(AppAppearance.allCases) { option in
                Label(option.title, systemImage: option.icon).tag(option)
            }
        }
        .pickerStyle(.inline)
        Divider()
        Picker("重点色", selection: $model.accent) {
            ForEach(AppAccent.allCases) { option in
                Text(option.title).tag(option)
            }
        }
        .pickerStyle(.inline)
    }

    private var notesTitle: String {
        let count = model.personal ? 0 : model.notes?.local?.filter {
            $0.status == "awaiting_content_review" && $0.approved != true
        }.count ?? 0
        return count > 0 ? "笔记 \(count)" : "笔记"
    }
}

struct RunningChip: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        Button { model.showWorkbench(.recognize) } label: {
            HStack(spacing: 6) {
                Circle().fill(AppTheme.accent(for: model.accent)).frame(width: 6, height: 6)
                if let l = model.activeLecture {
                    Text("\(l.courseTitle ?? "") · \(l.acquisitionProgress?.title ?? Labels.stage(l.stage ?? l.phase))")
                    if l.acquisitionProgress == nil, let f = l.fraction { Text(String(format: "%.0f%%", f * 100)).monospacedDigit().foregroundStyle(.secondary) }
                } else {
                    Text("识别中")
                }
                if let s = model.macmon.latest {
                    Text(String(format: "GPU %.0f%%", s.gpuPercent)).monospacedDigit().foregroundStyle(.secondary)
                }
            }
            .font(.caption)
        }
        .help("识别进行中，点击查看进度")
    }
}

struct ProjectPicker: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "folder.badge.questionmark").font(.system(size: 44, weight: .light)).foregroundStyle(.secondary)
            Text("找不到 iCourse 项目目录").font(.title2.weight(.semibold))
            Text("请选择包含 work/local-runtime 的项目根目录。").foregroundStyle(.secondary)
            Button("选择目录…") {
                let panel = NSOpenPanel()
                panel.canChooseDirectories = true; panel.canChooseFiles = false
                if panel.runModal() == .OK, let url = panel.url { model.setProject(url) }
            }
            .buttonStyle(.borderedProminent)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(AppTheme.paperBackground)
    }
}

/// Styles only the detached macOS full-screen titlebar window; never mutates the main window in windowed mode.
private struct FullScreenChrome: NSViewRepresentable {
    let reading: Bool
    let showQuestionDivider: Bool
    let questionPanelWidth: CGFloat
    let appearance: AppAppearance

    func makeCoordinator() -> Coordinator {
        Coordinator()
    }

    func makeNSView(context: Context) -> ChromeAnchorView {
        let view = ChromeAnchorView()
        view.onAttach = { [weak coordinator = context.coordinator] window in
            coordinator?.attach(to: window)
        }
        return view
    }

    func updateNSView(_ nsView: ChromeAnchorView, context: Context) {
        let coordinator = context.coordinator
        coordinator.reading = reading
        coordinator.showQuestionDivider = showQuestionDivider
        coordinator.questionPanelWidth = questionPanelWidth
        coordinator.appearance = appearance
        if let window = nsView.window {
            coordinator.attach(to: window)
        }
        coordinator.applyFullScreenChrome()
    }

    final class ChromeAnchorView: NSView {
        var onAttach: ((NSWindow?) -> Void)?

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            onAttach?(window)
        }
    }

    private final class WeakView {
        weak var value: NSView?
        init(_ value: NSView) { self.value = value }
    }

    @MainActor
    final class Coordinator {
        private weak var window: NSWindow?
        private var observers: [NSObjectProtocol] = []
        private weak var styledTitlebarWindow: NSWindow?
        private weak var paperBackdropView: DynamicColorView?
        private weak var fullScreenDividerView: DynamicColorView?
        private var hiddenSystemViews: [WeakView] = []

        var reading = false
        var showQuestionDivider = false
        var questionPanelWidth: CGFloat = 390
        var appearance: AppAppearance = .system

        deinit {
            for observer in observers {
                NotificationCenter.default.removeObserver(observer)
            }
        }

        func attach(to window: NSWindow?) {
            guard self.window !== window else { return }
            for observer in observers {
                NotificationCenter.default.removeObserver(observer)
            }
            observers.removeAll()
            tearDownFullScreenChrome()
            self.window = window
            guard let window else { return }

            let center = NotificationCenter.default
            observers.append(center.addObserver(forName: NSWindow.didEnterFullScreenNotification, object: window, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.applyFullScreenChrome()
                    try? await Task.sleep(for: .milliseconds(100))
                    self?.applyFullScreenChrome()
                }
            })
            observers.append(center.addObserver(forName: NSWindow.willExitFullScreenNotification, object: window, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.tearDownFullScreenChrome()
                }
            })
            observers.append(center.addObserver(forName: NSWindow.didExitFullScreenNotification, object: window, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.tearDownFullScreenChrome()
                }
            })
            observers.append(center.addObserver(forName: NSWindow.didResizeNotification, object: window, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.applyFullScreenChrome()
                }
            })
            observers.append(center.addObserver(forName: NSWindow.didChangeScreenNotification, object: window, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.applyFullScreenChrome()
                }
            })
            applyFullScreenChrome()
        }

        func applyFullScreenChrome() {
            guard let window, window.styleMask.contains(.fullScreen) else {
                tearDownFullScreenChrome()
                return
            }
            guard reading,
                  let (titlebarWindow, container) = fullScreenTitlebarContainer(for: window) else {
                tearDownFullScreenChrome()
                return
            }

            if styledTitlebarWindow !== titlebarWindow {
                styledTitlebarWindow?.backgroundColor = .windowBackgroundColor
                styledTitlebarWindow = titlebarWindow
            }
            titlebarWindow.backgroundColor = AppTheme.paperNSColor

            let titlebarView = container.subviews.first { view in
                let name = NSStringFromClass(type(of: view))
                return name.contains("NSTitlebarView") && !name.contains("Background") && !name.contains("Decoration")
            }

            for view in container.subviews {
                let name = NSStringFromClass(type(of: view))
                if (name.contains("TitlebarBackground") || name.contains("TitlebarDecoration")), !view.isHidden {
                    if !hiddenSystemViews.contains(where: { $0.value === view }) {
                        hiddenSystemViews.append(WeakView(view))
                    }
                    view.isHidden = true
                }
            }

            let backdrop: DynamicColorView
            if let existing = paperBackdropView, existing.superview === container {
                backdrop = existing
            } else {
                paperBackdropView?.removeFromSuperview()
                let created = DynamicColorView(colorProvider: { AppTheme.paperNSColor })
                created.autoresizingMask = [.width, .height]
                if let titlebarView {
                    container.addSubview(created, positioned: .below, relativeTo: titlebarView)
                } else {
                    container.addSubview(created, positioned: .below, relativeTo: container.subviews.first)
                }
                paperBackdropView = created
                backdrop = created
            }
            backdrop.frame = container.bounds
            backdrop.updateColor()

            if showQuestionDivider {
                let hairline: DynamicColorView
                if let existing = fullScreenDividerView, existing.superview === container {
                    hairline = existing
                } else {
                    fullScreenDividerView?.removeFromSuperview()
                    let created = DynamicColorView(colorProvider: { .separatorColor })
                    created.autoresizingMask = [.minXMargin, .height]
                    container.addSubview(created, positioned: .above, relativeTo: backdrop)
                    fullScreenDividerView = created
                    hairline = created
                }
                let x = container.bounds.width - questionPanelWidth - 1
                hairline.frame = NSRect(x: x, y: 0, width: 1, height: container.bounds.height)
                hairline.updateColor()
            } else {
                fullScreenDividerView?.removeFromSuperview()
                fullScreenDividerView = nil
            }
        }

        private func tearDownFullScreenChrome() {
            paperBackdropView?.removeFromSuperview()
            paperBackdropView = nil
            fullScreenDividerView?.removeFromSuperview()
            fullScreenDividerView = nil
            for ref in hiddenSystemViews {
                ref.value?.isHidden = false
            }
            hiddenSystemViews.removeAll()
            styledTitlebarWindow?.backgroundColor = .windowBackgroundColor
            styledTitlebarWindow = nil
        }

        private func fullScreenTitlebarContainer(for window: NSWindow) -> (NSWindow, NSView)? {
            if let titlebarWindow = window.standardWindowButton(.closeButton)?.superview?.window,
               titlebarWindow !== window,
               let contentView = titlebarWindow.contentView {
                return (titlebarWindow, findTitlebarContainer(in: contentView) ?? contentView)
            }
            for candidate in NSApp.windows where candidate !== window {
                let className = NSStringFromClass(type(of: candidate))
                if className.contains("NSToolbarFullScreenWindow"),
                   candidate.screen == window.screen,
                   let contentView = candidate.contentView {
                    return (candidate, findTitlebarContainer(in: contentView) ?? contentView)
                }
            }
            return nil
        }

        private func findTitlebarContainer(in root: NSView) -> NSView? {
            if NSStringFromClass(type(of: root)).contains("NSTitlebarContainerView") {
                return root
            }
            for subview in root.subviews {
                if let match = findTitlebarContainer(in: subview) {
                    return match
                }
            }
            return nil
        }
    }

    final class DynamicColorView: NSView {
        private let colorProvider: () -> NSColor

        init(colorProvider: @escaping () -> NSColor) {
            self.colorProvider = colorProvider
            super.init(frame: .zero)
            wantsLayer = true
            updateColor()
        }

        required init?(coder: NSCoder) {
            nil
        }

        override func hitTest(_ point: NSPoint) -> NSView? {
            nil
        }

        override func viewDidChangeEffectiveAppearance() {
            super.viewDidChangeEffectiveAppearance()
            updateColor()
        }

        func updateColor() {
            effectiveAppearance.performAsCurrentDrawingAppearance {
                layer?.backgroundColor = colorProvider().cgColor
            }
        }
    }
}
