import SwiftUI

struct ReadingHistory {
    private var ids: [String] = []
    private var index = -1
    var canGoBack: Bool { index > 0 }
    var canGoForward: Bool { index + 1 < ids.count }

    mutating func visit(_ id: String) {
        if index >= 0 && ids[index] == id { return }
        ids.removeSubrange((index + 1)...)
        ids.append(id)
        if ids.count > 100 { ids.removeFirst() }
        index = ids.count - 1
    }

    mutating func move(back: Bool) -> String? {
        guard back ? canGoBack : canGoForward else { return nil }
        index += back ? -1 : 1
        return ids[index]
    }
}

struct StudyHeader: View {
    @Environment(AppModel.self) private var model
    @Environment(\.openSettings) private var openSettings
    let search: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            Menu {
                Text(model.personal ? "个人工作区" : "项目工作区")
                Button("切换工作区…") { model.settingsPage = .workspace; openSettings() }
            } label: {
                HStack(spacing: 5) {
                    Text("iCourseNotes").font(.system(size: 18, weight: .bold)).tracking(-0.5)
                        .lineLimit(1).minimumScaleFactor(0.8)
                    Image(systemName: "chevron.down").font(.caption2).foregroundStyle(.secondary)
                }
            }
            .menuIndicator(.hidden).menuStyle(.button).buttonStyle(.plain)
            Spacer(minLength: 0)
            Button(action: search) { Image(systemName: "magnifyingglass") }
                .help("搜索笔记").accessibilityLabel("搜索笔记")
            Button { model.newRecognition = true } label: { Image(systemName: "plus") }
                .help("新建识别任务").accessibilityLabel("新建识别任务")
        }
        .buttonStyle(.plain).font(.system(size: 14, weight: .medium))
        .padding(.horizontal, 5).padding(.vertical, 5)
    }
}

struct SidebarCourseHeading: View {
    @Environment(AppModel.self) private var model
    @Environment(\.openSettings) private var openSettings
    let title: String
    let latest: NoteRow?
    let count: Int
    let expanded: Bool
    let toggle: () -> Void
    @State private var hovered = false

    @ViewBuilder private var actions: some View {
        Button(expanded ? "收起课程" : "展开课程", action: toggle)
        if let latest { Button("阅读最新一讲") { model.selectedNote = latest } }
        if model.personal {
            Button("管理课程订阅…") { model.settingsPage = .courses; openSettings() }
        }
        Button("批量导出…") { model.showBatchExport = true }
    }

    var body: some View {
        HStack(spacing: 4) {
            Button(action: toggle) {
                HStack(spacing: 9) {
                    Image(systemName: expanded ? "folder.fill" : "folder")
                        .foregroundStyle(.secondary).frame(width: 16)
                    Text(title).lineLimit(1)
                    Spacer(minLength: 0)
                }.contentShape(Rectangle())
            }
            .accessibilityLabel("\(title)，\(count) 堂笔记")
            .accessibilityValue(expanded ? "已展开" : "已收起")
            Menu { actions } label: { Image(systemName: "ellipsis").frame(width: 21, height: 21) }
                .menuIndicator(.hidden).menuStyle(.button).accessibilityLabel("课程操作")
                .opacity(hovered ? 1 : 0)
        }
        .font(.system(size: 13.5)).buttonStyle(.plain)
        .padding(.horizontal, 7).frame(height: 31)
        .background(hovered ? AppTheme.hoverFill : Color.clear, in: RoundedRectangle(cornerRadius: 7))
        .contentShape(Rectangle()).onHover { hovered = $0 }.contextMenu { actions }
    }
}

struct StudyFooter: View {
    @Environment(AppModel.self) private var model
    @State private var justFinished = false
    private var queue: QueueInfo? {
        let queues = model.status?.queues ?? []
        return queues.first(where: { $0.coordinatorAlive })
            ?? queues.first(where: { $0.control == model.status?.latestControl }) ?? queues.first
    }

    var body: some View {
        let running = queue?.coordinatorAlive == true
        let active = running ? queue?.lectures.first { ["running", "starting"].contains($0.status) } : nil
        let pending = queue?.lectures.filter { $0.status == "pending" }.count ?? 0
        let failed = queue?.lectures.filter { $0.status == "failed" }.count ?? 0
        VStack(spacing: 9) {
            Button {
                model.selectedQueue = queue?.control
                model.section = .recognize
                Task { await model.refreshStatus() }
            } label: {
                VStack(spacing: 5) {
                    HStack {
                        Label(running ? "正在识别" : "识别任务", systemImage: "waveform")
                        Spacer()
                        Group {
                            if model.statusError != nil { Text("状态不可用").foregroundStyle(.orange) }
                            else if model.starting { Text("准备中") }
                            else if let active {
                                if pending > 0 { Text("另有 \(pending) 堂等待") }
                                else if active.stage == "asr", let f = active.fraction { Text(f, format: .percent) }
                                else { Text(Labels.stage(active.stage ?? active.phase)) }
                            } else if failed > 0 { Text("\(failed) 堂失败").foregroundStyle(.orange) }
                            else if queue?.canResume == true { Text("已暂停") }
                            else if justFinished { Text("已完成") }
                        }.font(.caption).foregroundStyle(.secondary)
                    }
                    if active?.stage == "asr", let f = active?.fraction { ProgressView(value: f).controlSize(.small) }
                }.contentShape(Rectangle())
            }
            HStack {
                if model.personal {
                    Label("仅保存在本机", systemImage: "internaldrive").foregroundStyle(.secondary)
                } else {
                    Button { model.section = .sync } label: {
                        Label(model.syncing ? "同步中…" : "同步", systemImage: "arrow.triangle.2.circlepath")
                        if let t = model.notes?.syncedAt { FreshnessLabel(prefix: "·", time: t, staleAfter: 86400) }
                    }
                }
                Spacer()
                SettingsLink { Image(systemName: "gearshape") }.help("设置").accessibilityLabel("设置")
            }
        }
        .onChange(of: running) { wasRunning, isRunning in
            justFinished = wasRunning && !isRunning && failed == 0 && queue?.canResume != true
                && queue?.lectures.contains(where: { ["completed", "awaiting_content_review"].contains($0.status) }) == true
        }
        .task(id: justFinished) {
            guard justFinished else { return }
            try? await Task.sleep(for: .seconds(4))
            if !Task.isCancelled { justFinished = false }
        }
        .font(.callout).buttonStyle(.plain).padding(16).background(AppTheme.sidebarBackground)
    }
}

struct RecognitionChooser: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("新建识别任务").font(.headline)
                Spacer()
                Button("关闭") { dismiss() }.disabled(model.starting).keyboardShortcut(.cancelAction)
            }.padding()
            Divider()
            RecognizeScreen(choosing: true)
        }
        .frame(width: 740, height: 510)
        .interactiveDismissDisabled(model.starting)
        .overlay(alignment: .bottom) {
            if let toast = model.toast { ToastView(toast: toast) }
        }
    }
}
