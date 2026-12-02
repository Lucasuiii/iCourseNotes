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
    @AppStorage("appAppearance") private var appearance = AppAppearance.system
    @NSApplicationDelegateAdaptor private var delegate: AppDelegate
    @FocusedValue(\.focusNoteSearch) private var focusNoteSearch

    var body: some Scene {
        Window("iCourseNotes", id: "main") {
            RootView(appearance: $appearance)
                .environment(model)
                .frame(minWidth: 1040, minHeight: 680)
                .onAppear { model.startup() }
                .onChange(of: appearance, initial: true) { _, newAppearance in
                    // Native views and the reader inherit the same AppKit appearance.
                    NSApp.appearance = newAppearance.nativeAppearance
                }
        }
        .windowToolbarStyle(.unified)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(after: .textEditing) {
                Button("搜索笔记…") { focusNoteSearch?() }
                    .keyboardShortcut("f")
                    .disabled(focusNoteSearch == nil)
            }
            CommandMenu("识别") {
                Button("检查新回放") { model.section = .recognize; Task { await model.scan() } }.keyboardShortcut("r", modifiers: [.command, .shift])
                Button("拉取 data 笔记") { Task { await model.syncNotes() } }.keyboardShortcut("s", modifiers: [.command, .shift])
                Divider()
                Menu("批量导出") {
                    Button("PDF…") { model.section = .notes; model.showBatchExport = true }
                        .keyboardShortcut("e", modifiers: [.command, .shift])
                    Button("Markdown…") { model.section = .notes; model.showBatchMarkdownExport = true }
                }
            }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

struct RootView: View {
    @Environment(AppModel.self) private var model
    @Binding var appearance: AppAppearance

    var body: some View {
        @Bindable var model = model
        Group {
            if model.bridge == nil {
                ProjectPicker()
            } else {
                switch model.section {
                case .recognize: RecognizeScreen()
                case .notes: NotesScreen()
                case .sync: SyncScreen()
                }
            }
        }
        .toolbar {
            // Sections live in the toolbar instead of a sidebar, so reading keeps the full width.
            ToolbarItem(placement: .principal) {
                Picker("", selection: $model.section) {
                    ForEach(AppSection.allCases) { s in
                        Text(title(for: s)).tag(s)
                    }
                }
                .pickerStyle(.segmented)
                .frame(width: 216)
            }
            ToolbarItemGroup(placement: .primaryAction) {
                if model.currentQueue?.coordinatorAlive == true { RunningChip() }
                Menu {
                    Picker("外观", selection: $appearance) {
                        ForEach(AppAppearance.allCases) { option in
                            Label(option.title, systemImage: option.icon).tag(option)
                        }
                    }
                    .pickerStyle(.inline)
                } label: {
                    Label("外观", systemImage: appearance.icon)
                }
                .accessibilityLabel("外观")
                .accessibilityValue(appearance.title)
                .help("外观 · \(appearance.title)")
            }
            // Same place on every tab; page actions stay on the right.
            ToolbarItem(placement: .navigation) {
                if model.bridge != nil { AttentionButton() }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if model.bridge != nil { model.refreshCloudIfStale() }
        }
        .overlay(alignment: .bottom) {
            if let e = model.exporting {
                ExportProgress(done: e.done, total: e.total, label: e.label)
            } else if let t = model.toast {
                ToastView(toast: t).transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.spring(duration: 0.35), value: model.toast)
    }

    private func title(for s: AppSection) -> String {
        let n: Int
        switch s {
        case .recognize: n = model.inventory?.ready?.filter { $0.selectable == true }.count ?? 0
        case .notes: n = model.notes?.local?.filter { $0.status == "awaiting_content_review" && $0.approved != true }.count ?? 0
        case .sync: n = model.notes?.local?.filter { $0.approved == true && $0.publicationStatus == nil }.count ?? 0
        }
        return n > 0 ? "\(s.title) \(n)" : s.title
    }
}

/// Compact toolbar status while a queue is recognising; click to open 识别.
struct RunningChip: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        Button { model.section = .recognize } label: {
            HStack(spacing: 6) {
                Circle().fill(.blue).frame(width: 6, height: 6)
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
    }
}
