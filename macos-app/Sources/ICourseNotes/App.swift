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
            if reading && notesToolbar.questions.open && model.selectedNote != nil {
                #if compiler(>=6.2)
                if #available(macOS 26.0, *) {
                    ToolbarItem(placement: .primaryAction) { questionTitle }
                        .sharedBackgroundVisibility(.hidden)
                } else {
                    ToolbarItem(placement: .primaryAction) { questionTitle }
                }
                #else
                ToolbarItem(placement: .primaryAction) { questionTitle }
                #endif
            }
            ToolbarItemGroup(placement: .primaryAction) {
                if model.bridge != nil, model.section == .notes {
                    if notesToolbar.questions.open, let row = model.selectedNote {
                        questionControls(row)
                    }
                    if notesToolbar.summaryOpen {
                        Button("返回正文", systemImage: "doc.text") { notesToolbar.onToggleSummary?() }
                            .help("返回正文")
                    } else {
                        Button { notesToolbar.questions.open.toggle() } label: {
                            Label(notesToolbar.questions.open ? "关闭随读提问" : "随读提问",
                                  systemImage: notesToolbar.questions.open ? "questionmark.bubble.fill" : "questionmark.bubble")
                        }
                        .keyboardShortcut("j", modifiers: [.command, .option])
                        .disabled(model.selectedNote == nil)
                        .help(notesToolbar.questions.open ? "关闭随读提问（⌘⌥J）" : "随读提问（⌘⌥J）")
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

    private var questionTitle: some View {
        let chat = notesToolbar.questions
        let title = chat.current.turns.isEmpty ? "随读提问" : chat.current.title
        // Reserve the trailing five compact toolbar buttons and their margins.
        let width = max(80, notesToolbar.questionPanelWidth - 196)
        return HStack(spacing: 0) {
            Menu {
                Button("关闭随读提问", systemImage: "xmark") { chat.open = false }
            } label: {
                Text(title).font(.headline).lineLimit(1)
            }
            .menuStyle(.borderlessButton)
            .fixedSize(horizontal: false, vertical: true)
            .help(title + " · 关闭随读提问")
        }
        .frame(width: width, alignment: .leading)
    }

    @ViewBuilder private func questionControls(_ row: NoteRow) -> some View {
        let chat = notesToolbar.questions
        Button { chat.create(row.id) } label: { Label("新建对话", systemImage: "plus") }
            .disabled(chat.busy || !chat.ready)
            .help("为当前笔记新建对话")
        Button { chat.showHistory = true } label: { Label("对话历史与收藏", systemImage: "clock.arrow.circlepath") }
            .disabled(chat.busy || !chat.ready)
            .help("对话历史与收藏")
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
