import SwiftUI

struct WindowConnection: ViewModifier {
    let model: AppModel
    @Environment(\.openWindow) private var openWindow

    func body(content: Content) -> some View {
        content.onAppear { model.connectWindows(openWindow) }
    }
}

struct WorkbenchButton: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        let running = model.currentQueue?.coordinatorAlive == true || model.installer.running
        Button {
            model.showWorkbench(running ? .recognize : nil)
        } label: {
            HStack(spacing: 5) {
                if running {
                    ProgressView().controlSize(.small)
                } else {
                    Image(systemName: "rectangle.grid.2x2")
                }
                Text("工作台")
            }
        }
        .help(running ? "查看识别与模型准备进度（⌘2）" : "打开独立工作台（⌘2）")
    }
}

struct WorkbenchScreen: View {
    @Environment(\.scenePhase) private var phase
    @Environment(AppModel.self) private var model

    private var recognizeTitle: String {
        let count = model.inventory?.ready?.filter { $0.selectable == true }.count ?? 0
        return count > 0 ? "识别 \(count)" : "识别"
    }

    private var syncTitle: String {
        let pending = model.notes?.local?.filter { $0.approved == true && $0.publicationStatus == nil }.count ?? 0
        return pending > 0 ? "同步 \(pending)" : "同步"
    }

    var body: some View {
        @Bindable var model = model
        VStack(spacing: 0) {
            if model.bridge == nil {
                ContentUnavailableView("请先在阅读窗口关联项目", systemImage: "folder")
            } else if !model.personal && model.workbenchTab == .sync {
                SyncScreen()
            } else {
                RecognizeScreen()
            }
        }
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button { model.showReader() } label: {
                    Label("阅读", systemImage: "book")
                }.help("回到阅读窗口（⌘1）")
            }
            if !model.personal && model.bridge != nil {
                ToolbarItem(placement: .principal) {
                    Picker("工作台", selection: $model.workbenchTab) {
                        Text(recognizeTitle).tag(WorkbenchTab.recognize)
                        Text(syncTitle).tag(WorkbenchTab.sync)
                    }.labelsHidden().pickerStyle(.segmented).frame(width: 190)
                }
            }
            ToolbarItemGroup(placement: .primaryAction) {
                if model.workbenchTab == .recognize,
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
                SettingsLink { Label("设置", systemImage: "gearshape") }
            }
        }
        // macOS can keep the scene mounted after its window closes.
        .onChange(of: phase, initial: true) {
            model.workbenchVisible = phase != .background
            if phase == .active { model.refreshPollIfStale() }
        }
        .overlay(alignment: .bottom) {
            if let toast = model.toast { ToastView(toast: toast) }
        }
    }
}
