import SwiftUI

struct WorkspaceReport: Decodable, Sendable {
    struct Course: Decodable, Sendable {
        let title: String
        let size, audio: Int64
    }
    let courses: [String: Course]?
    let free, notes, tasks, exports, model, partial: Int64
    let writable, media, sync, vad, weights: Bool
    let python: String
    let missing: [String]

    static func size(_ bytes: Int64) -> String {
        bytes < 0 ? "无法统计" : ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }

    func checks(personal: Bool) -> [(String, Bool, String)] {
        var rows = [
            ("Python " + python, missing.isEmpty, "缺少 " + missing.joined(separator: "、")),
            ("FFmpeg 与 ffprobe", media, "请检查媒体工具安装"),
            ("语音活动检测", vad, "找不到 VAD 模型"),
            ("语音模型权重", weights, personal ? "请在本地识别页准备模型" : "检查项目模型路径"),
            ("任务与导出目录", writable, "检查读写权限")
        ]
        if !personal { rows.append(("Git 与 GitHub CLI", sync, "检查 git 和 gh 安装")) }
        return rows
    }

    func summary(personal: Bool) -> String {
        let lines = checks(personal: personal).map { $0.0 + " · " + ($0.1 ? "已检测到" : $0.2) }
        return ([personal ? "个人工作区" : "项目工作区", ProcessInfo.processInfo.operatingSystemVersionString,
                 "磁盘可用 " + Self.size(free)] + lines).joined(separator: "\n")
    }
}

struct WorkspaceHealth: View {
    let model: AppModel
    let bridge: Bridge
    @State private var report: WorkspaceReport?
    @State private var running = false
    @State private var feedback = ""
    @State private var confirm = false
    @AppStorage("audioRetention") private var retention = -1
    @State private var proposed: Int?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label(bridge.personal ? "个人工作区" : "项目工作区", systemImage: "internaldrive").font(.headline)
                Spacer()
                if running { ProgressView().controlSize(.small) }
                Button("重新检查") { Task { await refresh() } }.disabled(running)
            }
            if !feedback.isEmpty { Text(feedback).font(.callout).textSelection(.enabled) }
            if let r = report {
                GroupBox {
                    VStack(alignment: .leading, spacing: 11) {
                        LabeledContent("磁盘可用空间", value: WorkspaceReport.size(r.free)).font(.headline)
                        Divider()
                        location("笔记库与扫描记录", r.notes, "work/local-app")
                        location("任务与中间文件", r.tasks, "work")
                        location("导出文件", r.exports, "outputs")
                        HStack {
                            Text("语音模型目录")
                            Spacer()
                            Text(WorkspaceReport.size(r.model))
                        }
                        if bridge.personal && r.partial > 0 {
                            Button("清除未完成下载（" + WorkspaceReport.size(r.partial) + "）…") { confirm = true }
                                .disabled(running || model.installer.running)
                        }
                        if let courses = r.courses, !courses.isEmpty {
                            DisclosureGroup("各课程任务占用") {
                                let ids = model.courseSequence.sorted(courses.keys.sorted()) { ("", $0, courses[$0]?.title ?? "") }
                                ForEach(ids, id: \.self) { id in
                                    if let item = courses[id] {
                                        LabeledContent(item.title + " · " + id, value: WorkspaceReport.size(item.size))
                                    }
                                }
                            }
                        }
                        if bridge.personal {
                            Picker("已完成任务的临时音频", selection: Binding(get: { retention }, set: {
                                if $0 < 0 { retention = -1 } else { proposed = $0 }
                            })) {
                                Text("保留").tag(-1)
                                Text("完成后清理").tag(0)
                                Text("保留 7 天").tag(7)
                                Text("保留 30 天").tag(30)
                            }
                            Text("可清理 " + WorkspaceReport.size(r.courses?.values.reduce(0) { $0 + $1.audio } ?? 0)
                                 + "。保留笔记、转录、原视频和恢复检查点。")
                                .font(.caption).foregroundStyle(.secondary)
                                .alert("启用自动清理？", isPresented: Binding(get: { proposed != nil }, set: { if !$0 { proposed = nil } })) {
                                    Button("取消", role: .cancel) {}
                                    Button("启用", role: .destructive) {
                                        guard let days = proposed else { return }
                                        retention = days
                                        Task { await refresh(days: days) }
                                    }
                                } message: { Text("现在、启动时和任务完成后检查。达到所选期限的临时解码音频将永久移除。") }
                        }
                        Text("按文件大小估算。模型目录可能由多个工作区共用，未完成的下载可能计入其中。")
                            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }.padding(8).monospacedDigit()
                }
                GroupBox {
                    VStack(alignment: .leading, spacing: 11) {
                        HStack {
                            Text("环境诊断").font(.headline)
                            Spacer()
                            Button("复制脱敏报告") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(r.summary(personal: bridge.personal), forType: .string)
                                feedback = "已复制环境检查结果，不含路径、账号或课程。"
                            }
                        }
                        Divider()
                        ForEach(r.checks(personal: bridge.personal), id: \.0) { name, ok, hint in
                            HStack(alignment: .top) {
                                Image(systemName: ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                    .foregroundStyle(ok ? Color.green : Color.orange)
                                Text(name)
                                Spacer()
                                Text(ok ? "已检测到" : hint).foregroundStyle(.secondary)
                                    .multilineTextAlignment(.trailing).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        Text("仅检查文件、依赖和权限。登录状态请在校园账号页验证。")
                            .font(.caption).foregroundStyle(.secondary)
                    }.padding(8)
                }
            }
        }
        .task { await refresh() }
        .confirmationDialog("清除未完成的模型下载？", isPresented: $confirm, titleVisibility: .visible) {
            Button("清除未完成下载", role: .destructive) { Task { await refresh(clear: true) } }
        } message: { Text("将永久删除应用下载目录中的模型分片，之后需要重新下载。已完成的文件、笔记和任务不受影响。") }
    }

    private func location(_ title: String, _ bytes: Int64, _ path: String) -> some View {
        HStack {
            Text(title)
            Spacer()
            Text(WorkspaceReport.size(bytes))
            Button {
                NSWorkspace.shared.open(bridge.projectRoot.appending(path: path))
            } label: { Image(systemName: "folder") }
            .buttonStyle(.borderless).help("在访达中打开" + title)
        }
    }

    @MainActor private func refresh(clear: Bool = false, days: Int? = nil) async {
        guard !running, !clear || (bridge.personal && !model.installer.running) else { return }
        running = true
        feedback = ""
        defer { running = false }
        do {
            let result: WorkspaceReport = try await Task.detached {
                var request: [String: Any] = ["personal": bridge.personal, "model": ModelInstaller.location.path, "clear": clear]
                request["audioDays"] = days
                return try bridge.exchange("mac_health.py", in: bridge.projectRoot, request: request,
                                    timeout: 60)
            }.value
            report = result
            if clear {
                feedback = "已清除下载分片。"
                model.installer.inspect(bridge)
            }
        } catch {
            report = nil
            feedback = clear ? "清理未完成，请确认下载已暂停并重新检查。" :
                "无法运行诊断。请检查工作区权限、Python 和后端版本，或重新安装完整包。"
        }
    }
}
