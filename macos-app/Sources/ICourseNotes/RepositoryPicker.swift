import SwiftUI

extension Notification.Name {
    static let repositoryChanged = Notification.Name("iCourseRepositoryChanged")
}

struct RepositoryPicker: View {
    let model: AppModel
    static let upstream = "Lucasuiii/iCourseNotes"
    @State private var input = ""
    @State private var confirming = false
    @State private var error = ""

    static func file(_ bridge: Bridge) -> URL {
        bridge.projectRoot.appending(path: "work/local-app/github-repository")
    }

    static func current(_ bridge: Bridge?) -> String {
        guard let bridge else { return upstream }
        return (try? String(contentsOf: file(bridge), encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? upstream
    }

    static func slug(_ input: String) -> String? {
        var value = input.trimmingCharacters(in: .whitespacesAndNewlines)
        for prefix in ["https://github.com/", "git@github.com:"] where value.hasPrefix(prefix) {
            value.removeFirst(prefix.count)
        }
        if value.hasSuffix("/") { value.removeLast() }
        if value.lowercased().hasSuffix(".git") { value.removeLast(4) }
        guard value.range(of: #"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$"#, options: .regularExpression) != nil,
              !value.lowercased().hasSuffix(".git") else { return nil }
        return value
    }

    var body: some View {
        let current = Self.current(model.bridge)
        let slug = Self.slug(input)
        VStack(alignment: .leading, spacing: 8) {
            Label(current, systemImage: "arrow.triangle.branch").font(.headline)
            HStack {
                TextField("用户名/仓库名 或 GitHub 地址", text: $input)
                Button("填入原仓库") { input = Self.upstream }
                Button("切换…") { confirming = true }
                    .disabled(slug == nil || slug?.lowercased() == current.lowercased() || model.busyAction != nil ||
                              model.syncing || model.publicationBusy || model.startingPush || model.status?.workerActive == true ||
                              model.status?.queues?.contains(where: \.coordinatorAlive) == true)
            }
            Text("可使用自己的 fork。需准备 data 分支、匹配的加密密钥和 GitHub 权限。云端任务还需在 fork 启用 Actions。")
                .font(.caption).foregroundStyle(.secondary)
            if !error.isEmpty { Text(error).foregroundStyle(.orange) }
        }
        .onAppear { input = current }
        .alert("将同步仓库切换至 \(slug ?? "")？", isPresented: $confirming) {
            Button("取消", role: .cancel) {}
            Button("切换") {
                guard let bridge = model.bridge, let slug else { return }
                do {
                    let file = Self.file(bridge)
                    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
                    try slug.write(to: file, atomically: true, encoding: .utf8)
                    NotificationCenter.default.post(name: .repositoryChanged, object: nil)
                } catch { self.error = "未能保存仓库，请检查项目目录权限。" }
            }
        } message: {
            Text("将重新载入笔记和队列。后续扫描、占用标记和推送均使用所选仓库。旧任务保留在原仓库下。已运行的 MCP 服务需要重启。")
        }
    }
}
