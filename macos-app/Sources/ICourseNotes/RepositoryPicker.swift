import SwiftUI

struct RepositoryPicker: View {
    let model: AppModel
    let bridge: Bridge
    let hasChanges: Bool
    let reload: () -> Void
    @State private var editing = false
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

    private var blockedReason: String? {
        if hasChanges { return "请先保存或还原设置中的更改。" }
        if model.busyAction != nil || model.scanning || model.starting || model.syncing ||
            model.publicationBusy || model.startingPush || model.installer.running || model.exporting != nil ||
            model.status?.workerActive == true || model.status?.queues?.contains(where: \.coordinatorAlive) == true {
            return "请等任务完成或暂停后再更改仓库。"
        }
        return nil
    }

    var body: some View {
        let current = Self.current(bridge)
        HStack(spacing: 13) {
            Image(systemName: "arrow.triangle.branch")
                .font(.title2).foregroundStyle(.tint).frame(width: 35, height: 35)
                .background(.tint.opacity(0.1), in: RoundedRectangle(cornerRadius: 9))
            VStack(alignment: .leading, spacing: 4) {
                Text("GitHub 同步仓库").font(.headline)
                Text(current).font(.callout).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle).help(current)
            }
            Spacer()
            Button("更改…") {
                input = current
                error = ""
                editing = true
            }
            .disabled(blockedReason != nil)
            .help(blockedReason ?? "选择 GitHub 仓库或自己的 fork")
        }
        .sheet(isPresented: $editing) { editor(current) }
    }

    private func editor(_ current: String) -> some View {
        let slug = Self.slug(input)
        let unchanged = slug?.lowercased() == current.lowercased()
        return VStack(alignment: .leading, spacing: 16) {
            Text("更改同步仓库").font(.title2.weight(.semibold))
            VStack(alignment: .leading, spacing: 7) {
                TextField("用户名/仓库名或 GitHub 地址", text: $input)
                    .textFieldStyle(.roundedBorder).controlSize(.large)
                    .onChange(of: input) { error = "" }
                if slug == nil && !input.isEmpty {
                    Text("请填写 owner/repo 或完整的 GitHub 仓库地址。").foregroundStyle(.orange)
                } else {
                    Text("可使用自己的 fork。请确认有 data 分支、匹配的加密密钥和读写权限。使用云端识别还需启用 Actions。")
                        .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }.font(.callout)
            if let reason = blockedReason { Text(reason).foregroundStyle(.secondary) }
            if !error.isEmpty { Text(error).foregroundStyle(.orange) }
            HStack {
                if slug?.lowercased() != Self.upstream.lowercased() {
                    Button("恢复默认仓库") { input = Self.upstream }.buttonStyle(.link)
                }
                Spacer()
                Button("取消") { editing = false }.keyboardShortcut(.cancelAction)
                Button("切换…") { confirming = true }
                    .keyboardShortcut(.defaultAction)
                    .disabled(slug == nil || unchanged || blockedReason != nil)
            }
        }
        .padding(24).frame(width: 460).background(AppTheme.paperBackground)
        .alert("将同步仓库切换至 \(slug ?? "")？", isPresented: $confirming) {
            Button("取消", role: .cancel) {}
            Button("切换") {
                guard let slug, blockedReason == nil else { return }
                do {
                    let file = Self.file(bridge)
                    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
                    try slug.write(to: file, atomically: true, encoding: .utf8)
                    editing = false
                    reload()
                } catch { self.error = "未能保存仓库，请检查项目目录权限。" }
            }
        } message: {
            Text("将重新载入笔记和队列。扫描、占用标记和推送会使用新仓库，旧任务仍保留在原仓库下。已运行的 MCP 服务需要重启。")
        }
    }
}
